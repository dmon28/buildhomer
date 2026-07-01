import math
from datetime import datetime, timedelta, timezone
from typing import Optional
from supabase import Client
from ..llm_client import llm_structured


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    R = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def estimate_eta_minutes(distance_km: float, avg_speed_kmh: float = 20.0) -> int:
    return max(3, int((distance_km / avg_speed_kmh) * 60))


def find_available_van(
    sb: Client,
    route_id: str,
    pickup_lat: float,
    pickup_lng: float,
) -> Optional[dict]:
    active_statuses = ["available", "en_route"]

    resp = (
        sb.table("vehicles")
        .select("*")
        .eq("current_route_id", route_id)
        .in_("status", active_statuses)
        .execute()
    )
    vehicles = [v for v in (resp.data or []) if v["current_capacity"] < v["capacity"]]

    if not vehicles:
        resp2 = (
            sb.table("vehicles")
            .select("*")
            .in_("status", active_statuses)
            .execute()
        )
        vehicles = [v for v in (resp2.data or []) if v["current_capacity"] < v["capacity"]]

    if not vehicles:
        return None

    def score(v: dict) -> float:
        if v.get("current_lat") and v.get("current_lng"):
            dist = haversine_km(v["current_lat"], v["current_lng"], pickup_lat, pickup_lng)
        else:
            dist = 999.0
        capacity_ratio = v["current_capacity"] / max(v["capacity"], 1)
        return dist + capacity_ratio * 5

    return min(vehicles, key=score)


def assign_trip(sb: Client, trip: dict, vehicle: dict) -> dict:
    eta_minutes = 15
    if (
        vehicle.get("current_lat") and vehicle.get("current_lng")
        and trip.get("pickup_lat") and trip.get("pickup_lng")
    ):
        dist_km = haversine_km(
            vehicle["current_lat"], vehicle["current_lng"],
            trip["pickup_lat"], trip["pickup_lng"],
        )
        eta_minutes = estimate_eta_minutes(dist_km)

    now = datetime.now(tz=timezone.utc)
    arrival_iso = (now + timedelta(minutes=eta_minutes)).isoformat()

    new_capacity = vehicle["current_capacity"] + 1
    new_status = "full" if new_capacity >= vehicle["capacity"] else "en_route"

    sb.table("trips").update({
        "vehicle_id": vehicle["id"],
        "driver_id": vehicle.get("driver_id"),
        "status": "booked",
        "estimated_arrival_time": arrival_iso,
        "updated_at": now.isoformat(),
    }).eq("id", trip["id"]).execute()

    sb.table("vehicles").update({
        "current_capacity": new_capacity,
        "status": new_status,
    }).eq("id", vehicle["id"]).execute()

    return {
        "trip_id": trip["id"],
        "vehicle_id": vehicle["id"],
        "van_number": vehicle.get("van_number", "unknown"),
        "driver_id": vehicle.get("driver_id"),
        "eta_minutes": eta_minutes,
        "estimated_arrival": arrival_iso,
        "vehicle_capacity_remaining": vehicle["capacity"] - new_capacity,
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
                f"Pickup stops:\n{stops_text}\n\nReturn optimal stop order."
            ),
            output_schema=schema,
        )
        ordered_ids = result.get("ordered_stop_ids", [])
        id_map = {p["stop_id"]: p for p in pickups}
        return [id_map[sid] for sid in ordered_ids if sid in id_map]
    except Exception as e:
        print(f"Route optimization AI failed: {e}, using nearest-neighbor")
        return _nearest_neighbor(pickups, origin_lat, origin_lng)


def _nearest_neighbor(stops: list[dict], current_lat: float, current_lng: float) -> list[dict]:
    remaining = list(stops)
    ordered = []
    lat, lng = current_lat, current_lng
    while remaining:
        nearest = min(remaining, key=lambda s: haversine_km(lat, lng, s["lat"], s["lng"]))
        ordered.append(nearest)
        lat, lng = nearest["lat"], nearest["lng"]
        remaining.remove(nearest)
    return ordered


async def get_driver_manifest(sb: Client, vehicle_id: str) -> dict:
    resp = (
        sb.table("trips")
        .select("*")
        .eq("vehicle_id", vehicle_id)
        .in_("status", ["booked", "in_progress"])
        .execute()
    )
    trips = resp.data or []

    pickups = []
    for t in trips:
        rider_resp = (
            sb.table("users").select("full_name,phone_number")
            .eq("id", t["rider_id"]).limit(1).execute()
        )
        rider = rider_resp.data[0] if rider_resp.data else {}
        pickups.append({
            "stop_id": t["id"],
            "trip_id": t["id"],
            "rider_name": rider.get("full_name", "Unknown"),
            "rider_phone": rider.get("phone_number", ""),
            "address": t["origin_address"],
            "lat": t.get("pickup_lat"),
            "lng": t.get("pickup_lng"),
            "scheduled_time": t.get("scheduled_pickup_time"),
            "status": t["status"],
        })

    vehicle_resp = sb.table("vehicles").select("*").eq("id", vehicle_id).limit(1).execute()
    vehicle = vehicle_resp.data[0] if vehicle_resp.data else {}

    origin_lat = vehicle.get("current_lat") or 40.7282
    origin_lng = vehicle.get("current_lng") or -73.9442

    ordered_pickups = await optimize_route_order(pickups, origin_lat, origin_lng)

    return {
        "vehicle_id": vehicle_id,
        "van_number": vehicle.get("van_number", "unknown"),
        "total_riders": len(trips),
        "pickups": ordered_pickups,
        "generated_at": datetime.now(tz=timezone.utc).isoformat(),
    }
