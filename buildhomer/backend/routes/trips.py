import asyncio
from datetime import datetime, timezone, timedelta
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Request, BackgroundTasks, Query
from pydantic import BaseModel
from supabase import Client
from ..db import get_supabase
from ..agents.traffic_agent import analyze_commute, get_drive_duration, get_transit_duration
from ..agents.dispatcher_agent import find_available_van, assign_trip
from ..utils.dodo_handler import create_payment_intent
from ..utils.twilio_handler import send_trip_confirmation
from ..utils.mta_client import get_line_status

router = APIRouter(prefix="/trips", tags=["trips"])


# ── Commute Prediction (no DB needed) ─────────────────────────────────────────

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


# ── DB-backed endpoints ────────────────────────────────────────────────────────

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
    status: str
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


def _get_current_user(request: Request, sb: Client) -> dict:
    user_id = request.session.get("user_id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated.")
    resp = sb.table("users").select("*").eq("id", user_id).limit(1).execute()
    user = resp.data[0] if resp.data else None
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    return user


@router.post("/book")
async def book_trip(
    request: Request,
    body: BookTripRequest,
    background_tasks: BackgroundTasks,
    sb: Client = Depends(get_supabase),
):
    user = _get_current_user(request, sb)

    route_resp = (
        sb.table("routes").select("*")
        .eq("id", body.route_id).eq("is_active", True).limit(1).execute()
    )
    route = route_resp.data[0] if route_resp.data else None
    if not route:
        raise HTTPException(status_code=404, detail="Route not found or inactive.")

    scheduled_dt = datetime.fromisoformat(body.scheduled_pickup_time)
    if scheduled_dt.tzinfo is None:
        scheduled_dt = scheduled_dt.replace(tzinfo=timezone.utc)

    subway_lines = []
    if body.subway_line_context:
        subway_lines = [l.strip().upper() for l in body.subway_line_context.split(",")]
    elif route.get("subway_lines"):
        subway_lines = [l.strip().upper() for l in route["subway_lines"].split(",")]

    mta_disruption = False
    if subway_lines:
        try:
            mta_status = await get_line_status(subway_lines)
            mta_disruption = mta_status.get("has_disruption", False)
        except Exception:
            pass

    trip_data: dict = {
        "rider_id": user["id"],
        "route_id": route["id"],
        "origin_address": body.origin_address,
        "destination_work_address": body.destination_work_address,
        "pickup_lat": body.pickup_lat,
        "pickup_lng": body.pickup_lng,
        "dropoff_lat": body.dropoff_lat,
        "dropoff_lng": body.dropoff_lng,
        "scheduled_pickup_time": scheduled_dt.isoformat(),
        "subway_line_context": body.subway_line_context,
        "mta_disruption_detected": mta_disruption,
        "calendar_event_id": body.calendar_event_id,
        "urgency_score": body.urgency_score or 0.0,
        "fare_cents": route["fare_cents"],
        "status": "pending",
        "payment_status": "pending",
        "notes": body.notes,
    }
    if body.calendar_event_time:
        try:
            trip_data["calendar_event_time"] = datetime.fromisoformat(body.calendar_event_time).isoformat()
        except Exception:
            pass

    trip_resp = sb.table("trips").insert(trip_data).execute()
    trip = trip_resp.data[0]

    payment_ref = None
    if user.get("email"):
        try:
            payment_intent = await create_payment_intent(
                trip_id=trip["id"],
                rider_email=user["email"],
                amount_cents=route["fare_cents"],
            )
            sb.table("trips").update({
                "payment_provider_ref": payment_intent.get("id"),
            }).eq("id", trip["id"]).execute()
            payment_ref = payment_intent.get("client_secret") or payment_intent.get("id")
            sb.table("payments").insert({
                "trip_id": trip["id"],
                "rider_id": user["id"],
                "provider": "dodo",
                "provider_payment_id": payment_intent.get("id"),
                "amount_cents": route["fare_cents"],
                "status": "pending",
            }).execute()
        except Exception as e:
            print(f"Payment intent creation failed: {e}")

    pickup_lat = body.pickup_lat or route["origin_lat"]
    pickup_lng = body.pickup_lng or route["origin_lng"]

    vehicle = find_available_van(sb, route["id"], pickup_lat, pickup_lng)
    assignment = None
    if vehicle:
        assignment = assign_trip(sb, trip, vehicle)
        trip_resp2 = sb.table("trips").select("*").eq("id", trip["id"]).limit(1).execute()
        trip = trip_resp2.data[0] if trip_resp2.data else trip

    if user.get("phone_number") and assignment:
        background_tasks.add_task(
            send_trip_confirmation,
            user["phone_number"],
            trip["id"],
            assignment.get("van_number", "TBD"),
            f"{assignment.get('eta_minutes', '?')} min",
        )

    return {
        "trip_id": trip["id"],
        "status": trip["status"],
        "payment_status": trip["payment_status"],
        "payment_ref": payment_ref,
        "fare_cents": trip["fare_cents"],
        "mta_disruption_detected": mta_disruption,
        "assignment": assignment,
        "message": "Trip booked." if assignment else "Trip queued — no van available yet.",
    }


@router.get("/my/history")
async def my_trips(
    request: Request,
    limit: int = 20,
    sb: Client = Depends(get_supabase),
):
    user = _get_current_user(request, sb)
    resp = (
        sb.table("trips").select("*")
        .eq("rider_id", user["id"])
        .order("created_at", desc=True)
        .limit(limit)
        .execute()
    )
    return [
        {
            "id": t["id"],
            "status": t["status"],
            "payment_status": t["payment_status"],
            "origin_address": t["origin_address"],
            "destination_work_address": t["destination_work_address"],
            "scheduled_pickup_time": t["scheduled_pickup_time"],
            "fare_cents": t["fare_cents"],
            "created_at": t["created_at"],
        }
        for t in (resp.data or [])
    ]


@router.get("/{trip_id}", response_model=TripResponse)
async def get_trip(
    trip_id: str,
    request: Request,
    sb: Client = Depends(get_supabase),
):
    user = _get_current_user(request, sb)

    resp = sb.table("trips").select("*").eq("id", trip_id).limit(1).execute()
    trip = resp.data[0] if resp.data else None
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found.")

    if str(trip["rider_id"]) != str(user["id"]) and user.get("role") not in ("driver", "admin"):
        raise HTTPException(status_code=403, detail="Access denied.")

    van_number = None
    if trip.get("vehicle_id"):
        v_resp = sb.table("vehicles").select("van_number").eq("id", trip["vehicle_id"]).limit(1).execute()
        if v_resp.data:
            van_number = v_resp.data[0].get("van_number")

    eta_minutes = None
    if trip.get("estimated_arrival_time"):
        try:
            arr = datetime.fromisoformat(trip["estimated_arrival_time"].replace("Z", "+00:00"))
            now = datetime.now(tz=timezone.utc)
            eta_minutes = max(0, int((arr - now).total_seconds() / 60))
        except Exception:
            pass

    return TripResponse(
        id=trip["id"],
        rider_id=trip["rider_id"],
        route_id=trip["route_id"],
        status=trip["status"],
        payment_status=trip["payment_status"],
        fare_cents=trip["fare_cents"],
        origin_address=trip["origin_address"],
        destination_work_address=trip["destination_work_address"],
        scheduled_pickup_time=trip["scheduled_pickup_time"],
        estimated_arrival_time=trip.get("estimated_arrival_time"),
        van_number=van_number,
        eta_minutes=eta_minutes,
        mta_disruption_detected=trip.get("mta_disruption_detected", False),
        failsafe_triggered=trip.get("failsafe_triggered", False),
        created_at=trip["created_at"],
    )


@router.patch("/{trip_id}/status")
async def update_trip_status(
    trip_id: str,
    request: Request,
    body: TripStatusUpdateRequest,
    sb: Client = Depends(get_supabase),
):
    user = _get_current_user(request, sb)

    resp = sb.table("trips").select("*").eq("id", trip_id).limit(1).execute()
    trip = resp.data[0] if resp.data else None
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found.")

    if user.get("role") not in ("driver", "admin"):
        if str(trip["rider_id"]) != str(user["id"]):
            raise HTTPException(status_code=403, detail="Access denied.")
        if body.status != "cancelled":
            raise HTTPException(status_code=403, detail="Riders can only cancel trips.")

    now_iso = datetime.now(tz=timezone.utc).isoformat()
    update_data: dict = {"status": body.status, "updated_at": now_iso}
    if body.actual_pickup_time:
        update_data["actual_pickup_time"] = body.actual_pickup_time
    if body.actual_dropoff_time:
        update_data["actual_dropoff_time"] = body.actual_dropoff_time

    sb.table("trips").update(update_data).eq("id", trip_id).execute()
    return {"trip_id": trip_id, "status": body.status}


@router.post("/analyze-commute")
async def analyze_commute_endpoint(
    request: Request,
    sb: Client = Depends(get_supabase),
):
    user = _get_current_user(request, sb)

    if not user.get("home_address") or not user.get("work_address"):
        raise HTTPException(
            status_code=422,
            detail="Home and work address required. Update your profile first.",
        )

    subway_lines = []
    if user.get("subway_line_preference"):
        subway_lines = [l.strip().upper() for l in user["subway_line_preference"].split(",")]

    return await analyze_commute(
        origin_address=user["home_address"],
        destination_address=user["work_address"],
        subway_lines=subway_lines,
        urgency_score=0.5,
    )
