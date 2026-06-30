import os
import httpx
from datetime import datetime, timezone
from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from backend.models import Trip, Vehicle, TripStatus
from backend.utils.twilio_handler import send_failsafe_alert

UBER_FOR_BUSINESS_API_KEY = os.getenv("UBER_FOR_BUSINESS_API_KEY", "")
UBER_API_URL = "https://api.uber.com/v1.2"

LATE_THRESHOLD_MINUTES = 7


async def check_van_lateness(trip: Trip, vehicle: Vehicle) -> int:
    if not trip.scheduled_pickup_time or not vehicle.last_gps_update:
        return 0

    now = datetime.now(tz=timezone.utc)
    scheduled = trip.scheduled_pickup_time

    if scheduled.tzinfo is None:
        scheduled = scheduled.replace(tzinfo=timezone.utc)

    if now <= scheduled:
        return 0

    minutes_late = int((now - scheduled).total_seconds() / 60)
    return minutes_late


async def request_uber_fallback(
    pickup_address: str,
    dropoff_address: str,
    rider_name: str,
    trip_id: str,
) -> dict:
    if not UBER_FOR_BUSINESS_API_KEY:
        print(f"[UBER STUB] Requesting Uber for trip {trip_id[:8]}: {pickup_address} → {dropoff_address}")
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
        "fare_id": None,
        "product_id": "a1111c8c-c720-46c3-8534-2fcdd730040d",
        "start_address": pickup_address,
        "end_address": dropoff_address,
        "rider": {"first_name": rider_name.split()[0] if rider_name else "Rider"},
    }

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(
                f"{UBER_API_URL}/requests",
                headers=headers,
                json=payload,
            )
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
    except Exception as e:
        print(f"Uber fallback request failed: {e}")
        raise


async def trigger_failsafe_if_needed(
    db: AsyncSession,
    trip: Trip,
    vehicle: Vehicle,
    rider_phone: Optional[str] = None,
    rider_name: str = "Rider",
) -> Optional[dict]:
    if trip.failsafe_triggered:
        return None

    minutes_late = await check_van_lateness(trip, vehicle)

    if minutes_late < LATE_THRESHOLD_MINUTES:
        return None

    print(f"Failsafe triggered: trip {trip.id} is {minutes_late} min late")

    try:
        uber_result = await request_uber_fallback(
            pickup_address=trip.origin_address,
            dropoff_address=trip.destination_work_address,
            rider_name=rider_name,
            trip_id=str(trip.id),
        )

        trip.failsafe_triggered = True
        trip.failsafe_provider = "uber"
        trip.failsafe_ref = uber_result.get("request_id")
        trip.status = TripStatus.failsafe_triggered

        await db.commit()
        await db.refresh(trip)

        if rider_phone:
            try:
                send_failsafe_alert(rider_phone, str(trip.id), provider="Uber")
            except Exception as sms_err:
                print(f"Failsafe SMS failed: {sms_err}")

        return {
            "triggered": True,
            "minutes_late": minutes_late,
            "trip_id": str(trip.id),
            "uber_result": uber_result,
        }

    except Exception as e:
        print(f"Failsafe trigger failed: {e}")
        return {"triggered": False, "error": str(e)}


async def monitor_active_trips(db: AsyncSession) -> list[dict]:
    result = await db.execute(
        select(Trip).where(
            Trip.status.in_([TripStatus.booked, TripStatus.in_progress]),
            Trip.failsafe_triggered == False,
        )
    )
    active_trips = result.scalars().all()

    triggered = []
    for trip in active_trips:
        if not trip.vehicle_id:
            continue

        vehicle_result = await db.execute(
            select(Vehicle).where(Vehicle.id == trip.vehicle_id)
        )
        vehicle = vehicle_result.scalar_one_or_none()
        if not vehicle:
            continue

        outcome = await trigger_failsafe_if_needed(db, trip, vehicle)
        if outcome and outcome.get("triggered"):
            triggered.append(outcome)

    return triggered
