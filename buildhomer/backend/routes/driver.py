from datetime import datetime, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from supabase import Client
from ..db import get_supabase
from ..agents.dispatcher_agent import get_driver_manifest

router = APIRouter(prefix="/driver", tags=["driver"])


class GPSUpdateRequest(BaseModel):
    lat: float
    lng: float


class VehicleStatusUpdateRequest(BaseModel):
    status: str


class VehicleCreateRequest(BaseModel):
    license_plate: str
    van_number: str
    capacity: int = 14


def _get_driver_user(request: Request, sb: Client) -> dict:
    user_id = request.session.get("user_id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated.")
    resp = sb.table("users").select("*").eq("id", user_id).limit(1).execute()
    user = resp.data[0] if resp.data else None
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    if user.get("role") not in ("driver", "admin"):
        raise HTTPException(status_code=403, detail="Driver access required.")
    return user


def _get_driver_vehicle(driver: dict, sb: Client) -> dict:
    resp = sb.table("vehicles").select("*").eq("driver_id", driver["id"]).limit(1).execute()
    vehicle = resp.data[0] if resp.data else None
    if not vehicle:
        raise HTTPException(status_code=404, detail="No vehicle assigned to this driver.")
    return vehicle


@router.post("/vehicle")
async def register_vehicle(
    request: Request,
    body: VehicleCreateRequest,
    sb: Client = Depends(get_supabase),
):
    driver = _get_driver_user(request, sb)

    existing = sb.table("vehicles").select("id").eq("driver_id", driver["id"]).limit(1).execute()
    if existing.data:
        raise HTTPException(status_code=409, detail="Driver already has a registered vehicle.")

    plate_check = sb.table("vehicles").select("id").eq("license_plate", body.license_plate).limit(1).execute()
    if plate_check.data:
        raise HTTPException(status_code=409, detail="License plate already registered.")

    resp = sb.table("vehicles").insert({
        "driver_id": driver["id"],
        "license_plate": body.license_plate,
        "van_number": body.van_number,
        "capacity": body.capacity,
        "current_capacity": 0,
        "status": "offline",
    }).execute()
    vehicle = resp.data[0]

    return {
        "vehicle_id": vehicle["id"],
        "van_number": vehicle["van_number"],
        "license_plate": vehicle["license_plate"],
        "capacity": vehicle["capacity"],
        "status": vehicle["status"],
    }


@router.patch("/gps")
async def update_gps(
    request: Request,
    body: GPSUpdateRequest,
    sb: Client = Depends(get_supabase),
):
    driver = _get_driver_user(request, sb)
    vehicle = _get_driver_vehicle(driver, sb)

    now_iso = datetime.now(tz=timezone.utc).isoformat()
    sb.table("vehicles").update({
        "current_lat": body.lat,
        "current_lng": body.lng,
        "last_gps_update": now_iso,
    }).eq("id", vehicle["id"]).execute()

    return {
        "vehicle_id": vehicle["id"],
        "lat": body.lat,
        "lng": body.lng,
        "updated_at": now_iso,
    }


@router.patch("/status")
async def update_vehicle_status(
    request: Request,
    body: VehicleStatusUpdateRequest,
    sb: Client = Depends(get_supabase),
):
    driver = _get_driver_user(request, sb)
    vehicle = _get_driver_vehicle(driver, sb)

    resp = sb.table("vehicles").update({"status": body.status}).eq("id", vehicle["id"]).execute()
    updated = resp.data[0]
    return {"vehicle_id": updated["id"], "status": updated["status"]}


@router.get("/manifest")
async def get_manifest(
    request: Request,
    sb: Client = Depends(get_supabase),
):
    driver = _get_driver_user(request, sb)
    vehicle = _get_driver_vehicle(driver, sb)
    return await get_driver_manifest(sb, vehicle["id"])


@router.post("/trip/{trip_id}/pickup")
async def mark_pickup(
    trip_id: str,
    request: Request,
    sb: Client = Depends(get_supabase),
):
    driver = _get_driver_user(request, sb)

    trip_resp = sb.table("trips").select("*").eq("id", trip_id).limit(1).execute()
    trip = trip_resp.data[0] if trip_resp.data else None
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found.")
    if str(trip.get("driver_id")) != str(driver["id"]):
        raise HTTPException(status_code=403, detail="Not your trip.")

    now_iso = datetime.now(tz=timezone.utc).isoformat()
    sb.table("trips").update({
        "status": "in_progress",
        "actual_pickup_time": now_iso,
        "updated_at": now_iso,
    }).eq("id", trip_id).execute()

    return {"trip_id": trip_id, "status": "in_progress", "pickup_time": now_iso}


@router.post("/trip/{trip_id}/dropoff")
async def mark_dropoff(
    trip_id: str,
    request: Request,
    sb: Client = Depends(get_supabase),
):
    driver = _get_driver_user(request, sb)

    trip_resp = sb.table("trips").select("*").eq("id", trip_id).limit(1).execute()
    trip = trip_resp.data[0] if trip_resp.data else None
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found.")
    if str(trip.get("driver_id")) != str(driver["id"]):
        raise HTTPException(status_code=403, detail="Not your trip.")

    now_iso = datetime.now(tz=timezone.utc).isoformat()
    sb.table("trips").update({
        "status": "completed",
        "actual_dropoff_time": now_iso,
        "updated_at": now_iso,
    }).eq("id", trip_id).execute()

    if trip.get("vehicle_id"):
        v_resp = sb.table("vehicles").select("*").eq("id", trip["vehicle_id"]).limit(1).execute()
        vehicle = v_resp.data[0] if v_resp.data else None
        if vehicle and vehicle["current_capacity"] > 0:
            new_cap = vehicle["current_capacity"] - 1
            new_status = "en_route" if vehicle["status"] == "full" else vehicle["status"]
            sb.table("vehicles").update({
                "current_capacity": new_cap,
                "status": new_status,
            }).eq("id", vehicle["id"]).execute()

    return {"trip_id": trip_id, "status": "completed", "dropoff_time": now_iso}


@router.get("/vehicle/me")
async def get_my_vehicle(
    request: Request,
    sb: Client = Depends(get_supabase),
):
    driver = _get_driver_user(request, sb)
    vehicle = _get_driver_vehicle(driver, sb)

    return {
        "vehicle_id": vehicle["id"],
        "van_number": vehicle["van_number"],
        "license_plate": vehicle["license_plate"],
        "capacity": vehicle["capacity"],
        "current_capacity": vehicle["current_capacity"],
        "status": vehicle["status"],
        "current_lat": vehicle.get("current_lat"),
        "current_lng": vehicle.get("current_lng"),
        "last_gps_update": vehicle.get("last_gps_update"),
    }
