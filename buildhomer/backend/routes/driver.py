from datetime import datetime, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from backend.db import get_db
from backend.models import Vehicle, Trip, User, TripStatus, VehicleStatus
from backend.agents.dispatcher_agent import get_driver_manifest

router = APIRouter(prefix="/driver", tags=["driver"])


class GPSUpdateRequest(BaseModel):
    lat: float
    lng: float


class VehicleStatusUpdateRequest(BaseModel):
    status: VehicleStatus


class VehicleCreateRequest(BaseModel):
    license_plate: str
    van_number: str
    capacity: int = 14


async def _get_driver(request: Request, db: AsyncSession) -> User:
    user_id = request.session.get("user_id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated.")
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    if user.role.value not in ("driver", "admin"):
        raise HTTPException(status_code=403, detail="Driver access required.")
    return user


async def _get_driver_vehicle(driver: User, db: AsyncSession) -> Vehicle:
    result = await db.execute(select(Vehicle).where(Vehicle.driver_id == driver.id))
    vehicle = result.scalar_one_or_none()
    if not vehicle:
        raise HTTPException(status_code=404, detail="No vehicle assigned to this driver.")
    return vehicle


@router.post("/vehicle")
async def register_vehicle(
    request: Request,
    body: VehicleCreateRequest,
    db: AsyncSession = Depends(get_db),
):
    driver = await _get_driver(request, db)

    existing = await db.execute(select(Vehicle).where(Vehicle.driver_id == driver.id))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Driver already has a registered vehicle.")

    plate_check = await db.execute(
        select(Vehicle).where(Vehicle.license_plate == body.license_plate)
    )
    if plate_check.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="License plate already registered.")

    vehicle = Vehicle(
        driver_id=driver.id,
        license_plate=body.license_plate,
        van_number=body.van_number,
        capacity=body.capacity,
        current_capacity=0,
        status=VehicleStatus.offline,
    )
    db.add(vehicle)
    await db.commit()
    await db.refresh(vehicle)

    return {
        "vehicle_id": str(vehicle.id),
        "van_number": vehicle.van_number,
        "license_plate": vehicle.license_plate,
        "capacity": vehicle.capacity,
        "status": vehicle.status.value,
    }


@router.patch("/gps")
async def update_gps(
    request: Request,
    body: GPSUpdateRequest,
    db: AsyncSession = Depends(get_db),
):
    driver = await _get_driver(request, db)
    vehicle = await _get_driver_vehicle(driver, db)

    vehicle.current_lat = body.lat
    vehicle.current_lng = body.lng
    vehicle.last_gps_update = datetime.now(tz=timezone.utc)

    await db.commit()

    return {
        "vehicle_id": str(vehicle.id),
        "lat": body.lat,
        "lng": body.lng,
        "updated_at": vehicle.last_gps_update.isoformat(),
    }


@router.patch("/status")
async def update_vehicle_status(
    request: Request,
    body: VehicleStatusUpdateRequest,
    db: AsyncSession = Depends(get_db),
):
    driver = await _get_driver(request, db)
    vehicle = await _get_driver_vehicle(driver, db)

    vehicle.status = body.status
    await db.commit()
    await db.refresh(vehicle)

    return {
        "vehicle_id": str(vehicle.id),
        "status": vehicle.status.value,
    }


@router.get("/manifest")
async def get_manifest(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    driver = await _get_driver(request, db)
    vehicle = await _get_driver_vehicle(driver, db)

    manifest = await get_driver_manifest(db, str(vehicle.id))
    return manifest


@router.post("/trip/{trip_id}/pickup")
async def mark_pickup(
    trip_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    driver = await _get_driver(request, db)

    result = await db.execute(select(Trip).where(Trip.id == trip_id))
    trip = result.scalar_one_or_none()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found.")

    if str(trip.driver_id) != str(driver.id):
        raise HTTPException(status_code=403, detail="Not your trip.")

    trip.status = TripStatus.in_progress
    trip.actual_pickup_time = datetime.now(tz=timezone.utc)
    trip.updated_at = datetime.now(tz=timezone.utc)
    await db.commit()

    return {"trip_id": trip_id, "status": "in_progress", "pickup_time": trip.actual_pickup_time.isoformat()}


@router.post("/trip/{trip_id}/dropoff")
async def mark_dropoff(
    trip_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    driver = await _get_driver(request, db)

    result = await db.execute(select(Trip).where(Trip.id == trip_id))
    trip = result.scalar_one_or_none()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found.")

    if str(trip.driver_id) != str(driver.id):
        raise HTTPException(status_code=403, detail="Not your trip.")

    now = datetime.now(tz=timezone.utc)
    trip.status = TripStatus.completed
    trip.actual_dropoff_time = now
    trip.updated_at = now

    vehicle_result = await db.execute(select(Vehicle).where(Vehicle.id == trip.vehicle_id))
    vehicle = vehicle_result.scalar_one_or_none()
    if vehicle and vehicle.current_capacity > 0:
        vehicle.current_capacity -= 1
        if vehicle.current_capacity < vehicle.capacity and vehicle.status == VehicleStatus.full:
            vehicle.status = VehicleStatus.en_route

    await db.commit()

    return {"trip_id": trip_id, "status": "completed", "dropoff_time": trip.actual_dropoff_time.isoformat()}


@router.get("/vehicle/me")
async def get_my_vehicle(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    driver = await _get_driver(request, db)
    vehicle = await _get_driver_vehicle(driver, db)

    return {
        "vehicle_id": str(vehicle.id),
        "van_number": vehicle.van_number,
        "license_plate": vehicle.license_plate,
        "capacity": vehicle.capacity,
        "current_capacity": vehicle.current_capacity,
        "status": vehicle.status.value,
        "current_lat": vehicle.current_lat,
        "current_lng": vehicle.current_lng,
        "last_gps_update": vehicle.last_gps_update.isoformat() if vehicle.last_gps_update else None,
    }
