import asyncio
from datetime import datetime, timezone, timedelta
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Request, BackgroundTasks, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from ..db import get_db
from ..models import Trip, TripStatus, PaymentStatus, Route, User, Payment, Vehicle
from ..agents.dispatcher_agent import find_available_van, assign_trip
from ..agents.traffic_agent import analyze_commute, get_drive_duration, get_transit_duration
from ..utils.dodo_handler import create_payment_intent
from ..utils.twilio_handler import send_trip_confirmation
from ..utils.mta_client import get_line_status

router = APIRouter(prefix="/trips", tags=["trips"])


def _parse_arrival_time(desired_arrival_time: str) -> datetime:
    now = datetime.now(tz=timezone.utc)
    try:
        h, m = [int(x) for x in desired_arrival_time.split(':')]
        t = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if t < now:
            t += timedelta(days=1)
        return t
    except Exception:
        return now + timedelta(minutes=90)


def _fmt_time(dt: datetime) -> str:
    local = dt + timedelta(hours=-4)
    h, m = local.hour, local.minute
    period = 'AM' if h < 12 else 'PM'
    h = h % 12 or 12
    return f"{h:02d}:{m:02d} {period}"


@router.get("/predict-route")
async def predict_route(
    origin_address: str = Query(...),
    destination_address: str = Query(...),
    desired_arrival_time: str = Query("09:00"),
    subway_lines: Optional[str] = Query(None),
):
    arrival_dt = _parse_arrival_time(desired_arrival_time)
    now = datetime.now(tz=timezone.utc)

    drive_info, transit_info = None, None
    try:
        drive_info, transit_info = await asyncio.gather(
            get_drive_duration(origin_address, destination_address),
            get_transit_duration(origin_address, destination_address),
        )
    except Exception as e:
        print(f"[predict-route] traffic error: {e}")

    van_seconds = drive_info["duration_seconds"] if drive_info else 1800
    van_eta = max(5, (van_seconds // 60) + 5)
    subway_eta = (transit_info["duration_seconds"] // 60) if transit_info else None

    mta_delay = 0
    if subway_lines:
        lines = [l.strip().upper() for l in subway_lines.split(",") if l.strip()]
        try:
            mta = await get_line_status(lines)
            for d in mta.get("disruptions", []):
                mta_delay = max(mta_delay, d.get("delay_seconds", 0) // 60)
        except Exception as e:
            print(f"[predict-route] MTA error: {e}")
        if subway_eta and mta_delay:
            subway_eta += mta_delay

    pickup_dt = arrival_dt - timedelta(minutes=van_eta)
    if pickup_dt < now:
        pickup_dt = now + timedelta(minutes=5)
    dropoff_dt = pickup_dt + timedelta(minutes=van_eta)

    return {
        "van_eta_minutes": van_eta,
        "van_fare": 6.00,
        "seats_available": 14,
        "estimated_pickup_time": _fmt_time(pickup_dt),
        "estimated_dropoff_time": _fmt_time(dropoff_dt),
        "subway_eta_minutes": subway_eta,
        "mta_delay_minutes": mta_delay,
        "drive_info": drive_info,
        "transit_info": transit_info,
        "route_id": None,
    }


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


async def _get_current_user(request: Request, db: AsyncSession) -> User:
    user_id = request.session.get("user_id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated.")
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    return user


@router.post("/book")
async def book_trip(
    request: Request,
    body: BookTripRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    user = await _get_current_user(request, db)

    route_result = await db.execute(
        select(Route).where(Route.id == body.route_id, Route.is_active == True)
    )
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
        from ..utils.mta_client import get_line_status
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
        v_result = await db.execute(select(Vehicle).where(Vehicle.id == trip.vehicle_id))
        v = v_result.scalar_one_or_none()
        van_number = v.van_number if v else None

    eta_minutes = None
    if trip.estimated_arrival_time:
        now = datetime.now(tz=timezone.utc)
        arr = trip.estimated_arrival_time
        if arr.tzinfo is None:
            arr = arr.replace(tzinfo=timezone.utc)
        eta_minutes = max(0, int((arr - now).total_seconds() / 60))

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

    return await analyze_commute(
        origin_address=user.home_address,
        destination_address=user.work_address,
        subway_lines=subway_lines,
        urgency_score=0.5,
    )
