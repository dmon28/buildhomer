import os
import httpx
from datetime import datetime, timezone
from typing import Optional
from supabase import Client
from ..utils.twilio_handler import send_failsafe_alert

UBER_FOR_BUSINESS_API_KEY = os.getenv("UBER_FOR_BUSINESS_API_KEY", "")
UBER_API_URL = "https://api.uber.com/v1.2"
LATE_THRESHOLD_MINUTES = 7


def check_van_lateness(trip: dict, vehicle: dict) -> int:
    if not trip.get("scheduled_pickup_time") or not vehicle.get("last_gps_update"):
        return 0
    now = datetime.now(tz=timezone.utc)
    scheduled_str = trip["scheduled_pickup_time"]
    try:
        scheduled = datetime.fromisoformat(scheduled_str.replace("Z", "+00:00"))
    except Exception:
        return 0
    if scheduled.tzinfo is None:
        scheduled = scheduled.replace(tzinfo=timezone.utc)
    if now <= scheduled:
        return 0
    return int((now - scheduled).total_seconds() / 60)


async def request_uber_fallback(
    pickup_address: str,
    dropoff_address: str,
    rider_name: str,
    trip_id: str,
) -> dict:
    if not UBER_FOR_BUSINESS_API_KEY:
        print(f"[uber stub] trip {trip_id[:8]}: {pickup_address} → {dropoff_address}")
        return {
            "status": "stub",
            "provider": "uber",
            "trip_id": trip_id,
            "pickup": pickup_address,
            "dropoff": dropoff_address,
            "request_id": f"stub-{trip_id[:8]}",
        }

    headers = {
        "Authorization": f"Token {UBER_FOR_BUSINESS_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "product_id": "a1111c8c-c720-46c3-8534-2fcdd730040d",
        "start_address": pickup_address,
        "end_address": dropoff_address,
        "rider": {"first_name": (rider_name.split()[0] if rider_name else "Rider")},
    }
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.post(f"{UBER_API_URL}/requests", headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
    return {
        "status": "requested",
        "provider": "uber",
        "request_id": data.get("request_id"),
        "eta_minutes": data.get("pickup", {}).get("eta"),
        "driver_name": data.get("driver", {}).get("name"),
        "vehicle": data.get("vehicle", {}),
    }


async def trigger_failsafe_if_needed(
    sb: Client,
    trip: dict,
    vehicle: dict,
    rider_phone: Optional[str] = None,
    rider_name: str = "Rider",
) -> Optional[dict]:
    if trip.get("failsafe_triggered"):
        return None

    minutes_late = check_van_lateness(trip, vehicle)
    if minutes_late < LATE_THRESHOLD_MINUTES:
        return None

    print(f"[failsafe] trip {trip['id']} is {minutes_late} min late — escalating")

    try:
        uber_result = await request_uber_fallback(
            pickup_address=trip["origin_address"],
            dropoff_address=trip["destination_work_address"],
            rider_name=rider_name,
            trip_id=trip["id"],
        )

        sb.table("trips").update({
            "failsafe_triggered": True,
            "failsafe_provider": "uber",
            "failsafe_ref": uber_result.get("request_id"),
            "status": "failsafe_triggered",
            "updated_at": datetime.now(tz=timezone.utc).isoformat(),
        }).eq("id", trip["id"]).execute()

        if rider_phone:
            try:
                send_failsafe_alert(rider_phone, trip["id"], provider="Uber")
            except Exception as sms_err:
                print(f"[failsafe] SMS failed: {sms_err}")

        return {
            "triggered": True,
            "minutes_late": minutes_late,
            "trip_id": trip["id"],
            "uber_result": uber_result,
        }

    except Exception as e:
        print(f"[failsafe] trigger failed: {e}")
        return {"triggered": False, "error": str(e)}


async def monitor_active_trips(sb: Client) -> list[dict]:
    resp = (
        sb.table("trips")
        .select("*")
        .in_("status", ["booked", "in_progress"])
        .eq("failsafe_triggered", False)
        .execute()
    )
    active_trips = resp.data or []

    triggered = []
    for trip in active_trips:
        if not trip.get("vehicle_id"):
            continue
        v_resp = (
            sb.table("vehicles").select("*")
            .eq("id", trip["vehicle_id"]).limit(1).execute()
        )
        vehicle = v_resp.data[0] if v_resp.data else None
        if not vehicle:
            continue
        outcome = await trigger_failsafe_if_needed(sb, trip, vehicle)
        if outcome and outcome.get("triggered"):
            triggered.append(outcome)

    return triggered
