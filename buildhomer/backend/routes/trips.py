from datetime import datetime, timezone
from typing import Optional
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Request, status, BackgroundTasks
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from backend.db import get_db
from backend.models import Trip, TripStatus, PaymentStatus, Route, User, Payment
from backend.agents.dispatcher_agent import find_available_van, assign_trip
from backend.agents.traffic_agent import analyze_commute
from backend.utils.dodo_handler import create_payment_intent
from backend.utils.twilio_handler import send_trip_confirmation, send_mta_disruption_alert

router = APIRouter(prefix="/trips", tags=["trips"])


class BookTripRequest(BaseModel):
    route_id: str
    origin_address: str
    destination_work_address: str
    pickup_lat: Optional[float] = None
    pickup_lng: Optional[float] = None
    dropoff_lat: Optional[float] = None
    dropoff_lng: Optional[float] = None
    scheduled_pickup_time: str
    subway_line_context: Optional[str] = None
    calendar_event_id: Optional[str] = None
    calendar_event_time: Optional[str] = None
    urgency_score: Optional[float] = 0.0
    notes: Optional[str] = None


class TripStatusUpdateRequest(BaseModel):
    status: TripStatus
    actual_pickup_time: Optional[str] = None
    actual_dropoff_time: Optional[str] = None


class TripResponse(BaseModel):
    id: str
    rider_id: str
    route_id: str
    status: str
    payment_status: str
    fare_cents: int
    origin_address: str
    destination_work_address: str
    scheduled_pickup_time: str
    estimated_arrival_time: Optional[str]
    van_number: Optional[str]
    eta_minutes: Optional[int]
    mta_disruption_detected: bool
    failsafe_triggered: bool
    created_at: str

    class Config:
        from_attributes = True


async def _get_current_user(request: Request, db: AsyncSession) -> User:
    user_id = request.session.get("user_id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated.")
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    return user


@router.post("/book", response_model=dict)
async def book_trip(
    request: Request,
    body: BookTripRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    user = await _get_current_user(request, db)

    route_result = await db.execute(select(Route).where(Route.id == body.route_id, Route.is_active == True))
    route = route_result.scalar_one_or_none()
    if not route:
        raise HTTPException(status_code=404, detail="Route not found or inactive.")

    scheduled_dt = datetime.fromisoformat(body.scheduled_pickup_time)
    if scheduled_dt.tzinfo is None:
        scheduled_dt = scheduled_dt.replace(tzinfo=timezone.utc)

    subway_lines = []
    if body.subway_line_context:
        subway_lines = [l.strip().upper() for l in body.subway_line_context.split(",")]
    elif route.subway_lines:
        subway_lines = [l.strip().upper() for l in route.subway_lines.split(",")]

    mta_disruption = False
    if subway_lines:
        from backend.utils.mta_client import get_line_status
        try:
            mta_status = await get_line_status(subway_lines)
            mta_disruption = mta_status.get("has_disruption", False)
        except Exception:
            pass

    trip = Trip(
        rider_id=user.id,
        route_id=route.id,
        origin_address=body.origin_address,
        destination_work_address=body.destination_work_address,
        pickup_lat=body.pickup_lat,
        pickup_lng=body.pickup_lng,
        dropoff_lat=body.dropoff_lat,
        dropoff_lng=body.dropoff_lng,
        scheduled_pickup_time=scheduled_dt,
        subway_line_context=body.subway_line_context,
        mta_disruption_detected=mta_disruption,
        calendar_event_id=body.calendar_event_id,
        urgency_score=body.urgency_score or 0.0,
        fare_cents=route.fare_cents,
        status=TripStatus.pending,
        payment_status=PaymentStatus.pending,
        notes=body.notes,
    )

    if body.calendar_event_time:
        try:
            trip.calendar_event_time = datetime.fromisoformat(body.calendar_event_time)
        except Exception:
            pass

    db.add(trip)
    await db.flush()

    payment_ref = None
    if user.email:
        try:
            payment_intent = await create_payment_intent(
                trip_id=str(trip.id),
                rider_email=user.email,
                amount_cents=route.fare_cents,
            )
            trip.payment_provider_ref = payment_intent.get("id")
            payment_ref = payment_intent.get("client_secret") or payment_intent.get("id")

            payment = Payment(
                trip_id=trip.id,
                rider_id=user.id,
                provider="dodo",
                provider_payment_id=payment_intent.get("id"),
                amount_cents=route.fare_cents,
                status=PaymentStatus.pending,
            )
            db.add(payment)
        except Exception as e:
            print(f"Payment intent creation failed: {e}")

    pickup_lat = body.pickup_lat or route.origin_lat
    pickup_lng = body.pickup_lng or route.origin_lng

    vehicle = await find_available_van(db, str(route.id), pickup_lat, pickup_lng)
    assignment = None
    if vehicle:
        assignment = await assign_trip(db, trip, vehicle)
    else:
        await db.commit()

    await db.refresh(trip)

    if user.phone_number and assignment:
        background_tasks.add_task(
            send_trip_confirmation,
            user.phone_number,
            str(trip.id),
            assignment.get("van_number", "TBD"),
            f"{assignment.get('eta_minutes', '?')} min",
        )

    return {
        "trip_id": str(trip.id),
        "status": trip.status.value,
        "payment_status": trip.payment_status.value,
        "payment_ref": payment_ref,
        "fare_cents": trip.fare_cents,
        "mta_disruption_detected": mta_disruption,
        "assignment": assignment,
        "message": "Trip booked." if assignment else "Trip queued — no van available yet.",
    }


@router.get("/{trip_id}", response_model=TripResponse)
async def get_trip(
    trip_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    user = await _get_current_user(request, db)

    result = await db.execute(select(Trip).where(Trip.id == trip_id))
    trip = result.scalar_one_or_none()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found.")

    if str(trip.rider_id) != str(user.id) and user.role.value not in ("driver", "admin"):
        raise HTTPException(status_code=403, detail="Access denied.")

    van_number = None
    if trip.vehicle_id:
        from backend.models import Vehicle
        v_result = await db.execute(select(Vehicle).where(Vehicle.id == trip.vehicle_id))
        v = v_result.scalar_one_or_none()
        van_number = v.van_number if v else None

    eta_minutes = None
    if trip.estimated_arrival_time:
        now = datetime.now(tz=timezone.utc)
        arr = trip.estimated_arrival_time
        if arr.tzinfo is None:
            arr = arr.replace(tzinfo=timezone.utc)
        delta = int((arr - now).total_seconds() / 60)
        eta_minutes = max(0, delta)

    return TripResponse(
        id=str(trip.id),
        rider_id=str(trip.rider_id),
        route_id=str(trip.route_id),
        status=trip.status.value,
        payment_status=trip.payment_status.value,
        fare_cents=trip.fare_cents,
        origin_address=trip.origin_address,
        destination_work_address=trip.destination_work_address,
        scheduled_pickup_time=trip.scheduled_pickup_time.isoformat(),
        estimated_arrival_time=trip.estimated_arrival_time.isoformat() if trip.estimated_arrival_time else None,
        van_number=van_number,
        eta_minutes=eta_minutes,
        mta_disruption_detected=trip.mta_disruption_detected,
        failsafe_triggered=trip.failsafe_triggered,
        created_at=trip.created_at.isoformat(),
    )


@router.patch("/{trip_id}/status")
async def update_trip_status(
    trip_id: str,
    request: Request,
    body: TripStatusUpdateRequest,
    db: AsyncSession = Depends(get_db),
):
    user = await _get_current_user(request, db)

    result = await db.execute(select(Trip).where(Trip.id == trip_id))
    trip = result.scalar_one_or_none()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found.")

    if user.role.value not in ("driver", "admin"):
        if str(trip.rider_id) != str(user.id):
            raise HTTPException(status_code=403, detail="Access denied.")
        if body.status not in (TripStatus.cancelled,):
            raise HTTPException(status_code=403, detail="Riders can only cancel trips.")

    trip.status = body.status
    if body.actual_pickup_time:
        trip.actual_pickup_time = datetime.fromisoformat(body.actual_pickup_time)
    if body.actual_dropoff_time:
        trip.actual_dropoff_time = datetime.fromisoformat(body.actual_dropoff_time)

    trip.updated_at = datetime.now(tz=timezone.utc)
    await db.commit()
    await db.refresh(trip)

    return {"trip_id": trip_id, "status": trip.status.value}


@router.post("/analyze-commute")
async def analyze_commute_endpoint(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    user = await _get_current_user(request, db)

    if not user.home_address or not user.work_address:
        raise HTTPException(
            status_code=422,
            detail="Home and work address required. Update your profile first.",
        )

    subway_lines = []
    if user.subway_line_preference:
        subway_lines = [l.strip().upper() for l in user.subway_line_preference.split(",")]

    result = await analyze_commute(
        origin_address=user.home_address,
        destination_address=user.work_address,
        subway_lines=subway_lines,
        urgency_score=0.5,
    )
    return result


@router.get("/my/history")
async def my_trips(
    request: Request,
    limit: int = 20,
    db: AsyncSession = Depends(get_db),
):
    user = await _get_current_user(request, db)

    result = await db.execute(
        select(Trip)
        .where(Trip.rider_id == user.id)
        .order_by(Trip.created_at.desc())
        .limit(limit)
    )
    trips = result.scalars().all()

    return [
        {
            "id": str(t.id),
            "status": t.status.value,
            "payment_status": t.payment_status.value,
            "origin_address": t.origin_address,
            "destination_work_address": t.destination_work_address,
            "scheduled_pickup_time": t.scheduled_pickup_time.isoformat(),
            "fare_cents": t.fare_cents,
            "created_at": t.created_at.isoformat(),
        }
        for t in trips
    ]
