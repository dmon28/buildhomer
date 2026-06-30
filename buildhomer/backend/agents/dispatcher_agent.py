import math
from datetime import datetime, timedelta, timezone
from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from backend.models import Vehicle, Trip, Route, User, VehicleStatus, TripStatus
from backend.llm_client import llm_structured


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    R = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def estimate_eta_minutes(distance_km: float, avg_speed_kmh: float = 20.0) -> int:
    return max(3, int((distance_km / avg_speed_kmh) * 60))


async def find_available_van(
    db: AsyncSession,
    route_id: str,
    pickup_lat: float,
    pickup_lng: float,
) -> Optional[Vehicle]:
    result = await db.execute(
        select(Vehicle).where(
            Vehicle.current_route_id == route_id,
            Vehicle.status.in_([VehicleStatus.available, VehicleStatus.en_route]),
            Vehicle.current_capacity < Vehicle.capacity,
        )
    )
    vehicles = result.scalars().all()

    if not vehicles:
        result = await db.execute(
            select(Vehicle).where(
                Vehicle.status == VehicleStatus.available,
                Vehicle.current_capacity < Vehicle.capacity,
            )
        )
        vehicles = result.scalars().all()

    if not vehicles:
        return None

    def score(v: Vehicle) -> float:
        if v.current_lat and v.current_lng:
            dist = haversine_km(v.current_lat, v.current_lng, pickup_lat, pickup_lng)
        else:
            dist = 999.0
        capacity_ratio = v.current_capacity / max(v.capacity, 1)
        return dist + capacity_ratio * 5

    return min(vehicles, key=score)


async def assign_trip(
    db: AsyncSession,
    trip: Trip,
    vehicle: Vehicle,
) -> dict:
    eta_minutes = 15
    if vehicle.current_lat and vehicle.current_lng and trip.pickup_lat and trip.pickup_lng:
        dist_km = haversine_km(
            vehicle.current_lat, vehicle.current_lng,
            trip.pickup_lat, trip.pickup_lng,
        )
        eta_minutes = estimate_eta_minutes(dist_km)

    now = datetime.now(tz=timezone.utc)
    trip.vehicle_id = vehicle.id
    trip.driver_id = vehicle.driver_id
    trip.status = TripStatus.booked
    trip.estimated_arrival_time = now + timedelta(minutes=eta_minutes)

    vehicle.current_capacity += 1
    if vehicle.current_capacity >= vehicle.capacity:
        vehicle.status = VehicleStatus.full
    else:
        vehicle.status = VehicleStatus.en_route

    await db.commit()
    await db.refresh(trip)
    await db.refresh(vehicle)

    return {
        "trip_id": str(trip.id),
        "vehicle_id": str(vehicle.id),
        "van_number": vehicle.van_number,
        "driver_id": str(vehicle.driver_id),
        "eta_minutes": eta_minutes,
        "estimated_arrival": trip.estimated_arrival_time.isoformat(),
        "vehicle_capacity_remaining": vehicle.capacity - vehicle.current_capacity,
    }


async def optimize_route_order(
    pickups: list[dict],
    origin_lat: float,
    origin_lng: float,
) -> list[dict]:
    if len(pickups) <= 1:
        return pickups

    schema = {
        "ordered_stop_ids": "list of stop_id strings in optimal pickup order",
        "estimated_total_minutes": "integer",
        "reasoning": "string",
    }

    stops_text = "\n".join(
        f"- stop_id={p['stop_id']}, address={p['address']}, lat={p['lat']}, lng={p['lng']}"
        for p in pickups
    )

    try:
        result = await llm_structured(
            system_prompt=(
                "You are a route optimizer for a NYC van service. "
                "Given pickup stops, return the optimal order to minimize total travel time. "
                "Cluster stops geographically. Respond with JSON only."
            ),
            user_prompt=(
                f"Van current position: lat={origin_lat}, lng={origin_lng}\n"
                f"Pickup stops:\n{stops_text}\n\n"
                "Return optimal stop order."
            ),
            output_schema=schema,
        )
        ordered_ids = result.get("ordered_stop_ids", [])
        id_map = {p["stop_id"]: p for p in pickups}
        return [id_map[sid] for sid in ordered_ids if sid in id_map]
    except Exception as e:
        print(f"Route optimization AI failed: {e}, using nearest-neighbor")
        return _nearest_neighbor(pickups, origin_lat, origin_lng)


def _nearest_neighbor(
    stops: list[dict],
    current_lat: float,
    current_lng: float,
) -> list[dict]:
    remaining = list(stops)
    ordered = []
    lat, lng = current_lat, current_lng

    while remaining:
        nearest = min(
            remaining,
            key=lambda s: haversine_km(lat, lng, s["lat"], s["lng"]),
        )
        ordered.append(nearest)
        lat, lng = nearest["lat"], nearest["lng"]
        remaining.remove(nearest)

    return ordered


async def get_driver_manifest(db: AsyncSession, vehicle_id: str) -> dict:
    result = await db.execute(
        select(Trip).where(
            Trip.vehicle_id == vehicle_id,
            Trip.status.in_([TripStatus.booked, TripStatus.in_progress]),
        )
    )
    trips = result.scalars().all()

    pickups = []
    for t in trips:
        rider_result = await db.execute(select(User).where(User.id == t.rider_id))
        rider = rider_result.scalar_one_or_none()
        pickups.append({
            "stop_id": str(t.id),
            "trip_id": str(t.id),
            "rider_name": rider.full_name if rider else "Unknown",
            "rider_phone": rider.phone_number if rider else "",
            "address": t.origin_address,
            "lat": t.pickup_lat,
            "lng": t.pickup_lng,
            "scheduled_time": t.scheduled_pickup_time.isoformat() if t.scheduled_pickup_time else None,
            "status": t.status.value,
        })

    vehicle_result = await db.execute(select(Vehicle).where(Vehicle.id == vehicle_id))
    vehicle = vehicle_result.scalar_one_or_none()

    origin_lat = vehicle.current_lat or 40.7282 if vehicle else 40.7282
    origin_lng = vehicle.current_lng or -73.9442 if vehicle else -73.9442

    ordered_pickups = await optimize_route_order(pickups, origin_lat, origin_lng)

    return {
        "vehicle_id": vehicle_id,
        "van_number": vehicle.van_number if vehicle else "unknown",
        "total_riders": len(trips),
        "pickups": ordered_pickups,
        "generated_at": datetime.now(tz=timezone.utc).isoformat(),
    }
