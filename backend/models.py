"""
Buildhomer — backend/models.py

Database models (SQLAlchemy ORM) + API schemas (Pydantic) for the MVP.

Design notes:
- Multi-route ready from day 1 (Route table) so Phase 2 grid scaling needs no rewrite.
- Real-estate-aware from day 1: Trip captures precise origin address, verified
  pickup/dropoff timestamps, subway line context, and destination work address.
  This is the commute-reality dataset every later real estate phase is built on.
- Provider-agnostic: no Replit/Dodo/Twilio specifics leak into the schema.
"""

from datetime import datetime
from enum import Enum
from typing import Optional

from sqlalchemy import (
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import declarative_base, relationship
from pydantic import BaseModel, EmailStr, Field

Base = declarative_base()


# ---------------------------------------------------------------------------
# Enums (status vocabularies — kept as plain strings in the DB for portability)
# ---------------------------------------------------------------------------

class VehicleStatus(str, Enum):
    idle = "idle"
    en_route = "en_route"
    boarding = "boarding"
    delayed = "delayed"
    offline = "offline"


class TripStatus(str, Enum):
    pending = "pending"          # seat requested, not yet paid
    booked = "booked"            # paid, seat confirmed
    in_progress = "in_progress"  # rider picked up
    completed = "completed"      # dropped off
    failsafe = "failsafe"        # van failed, Uber fallback dispatched
    cancelled = "cancelled"


class PaymentStatus(str, Enum):
    pending = "pending"
    succeeded = "succeeded"
    failed = "failed"
    refunded = "refunded"


# ---------------------------------------------------------------------------
# ORM MODELS
# ---------------------------------------------------------------------------

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, nullable=False, index=True)
    phone = Column(String, unique=True, nullable=False, index=True)

    # OAuth token for read-only Google Calendar access (encrypted at rest upstream)
    calendar_token = Column(Text, nullable=True)

    # Payment provider customer/method reference (Dodo today; provider-agnostic field)
    payment_method_id = Column(String, nullable=True)

    # REAL ESTATE DATA ENGINE: precise home address, not just intersection.
    # Phase 2+ Commute Score and Phase 3 commute-first search depend on this.
    home_address = Column(String, nullable=True)
    home_lat = Column(Float, nullable=True)
    home_lng = Column(Float, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    trips = relationship("Trip", back_populates="user")
    payments = relationship("Payment", back_populates="user")


class Route(Base):
    __tablename__ = "routes"

    id = Column(Integer, primary_key=True, index=True)
    origin = Column(String, nullable=False)        # e.g. "31st St & Ditmars Blvd"
    destination = Column(String, nullable=False)   # e.g. "Grand Central Terminal"

    origin_lat = Column(Float, nullable=True)
    origin_lng = Column(Float, nullable=True)
    destination_lat = Column(Float, nullable=True)
    destination_lng = Column(Float, nullable=True)

    distance_miles = Column(Float, nullable=True)

    # Lower rank = higher priority when the dispatcher assigns vans across routes.
    priority_rank = Column(Integer, default=100, nullable=False)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    vehicles = relationship("Vehicle", back_populates="route")


class Vehicle(Base):
    __tablename__ = "vehicles"

    id = Column(Integer, primary_key=True, index=True)

    # Independent TLC-licensed operator (kept as a string ref for MVP;
    # promote to a Driver table when driver management gets its own surface).
    driver_id = Column(String, nullable=True, index=True)

    route_id = Column(Integer, ForeignKey("routes.id"), nullable=True)

    capacity = Column(Integer, default=15, nullable=False)

    # Live GPS — updated by the driver dashboard; read by the Fail-Safe Agent.
    gps_lat = Column(Float, nullable=True)
    gps_lng = Column(Float, nullable=True)
    gps_updated_at = Column(DateTime, nullable=True)

    status = Column(String, default=VehicleStatus.idle.value, nullable=False)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    route = relationship("Route", back_populates="vehicles")
    trips = relationship("Trip", back_populates="vehicle")


class Trip(Base):
    __tablename__ = "trips"

    id = Column(Integer, primary_key=True, index=True)

    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    vehicle_id = Column(Integer, ForeignKey("vehicles.id"), nullable=True)

    # --- REAL ESTATE DATA ENGINE (verified commute reality, captured per trip) ---
    # These four fields are what every later real estate phase is built on.
    origin_address = Column(String, nullable=True)        # precise pickup point
    destination_work_address = Column(String, nullable=True)  # where they actually work
    subway_line_context = Column(String, nullable=True)   # e.g. "N/W" — line being bypassed
    pickup_time = Column(DateTime, nullable=True)         # VERIFIED actual pickup
    dropoff_time = Column(DateTime, nullable=True)        # VERIFIED actual dropoff
    # door-to-desk minutes is derived (dropoff - pickup) but stored for fast querying
    door_to_desk_minutes = Column(Float, nullable=True)
    # ---------------------------------------------------------------------------

    fare_amount = Column(Float, default=6.00, nullable=False)
    status = Column(String, default=TripStatus.pending.value, nullable=False)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    user = relationship("User", back_populates="trips")
    vehicle = relationship("Vehicle", back_populates="trips")
    payment = relationship("Payment", back_populates="trip", uselist=False)


class Payment(Base):
    __tablename__ = "payments"

    id = Column(Integer, primary_key=True, index=True)

    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    trip_id = Column(Integer, ForeignKey("trips.id"), nullable=False)

    # Provider charge reference (Dodo today; field name stays provider-agnostic).
    provider_charge_id = Column(String, nullable=True, index=True)

    amount = Column(Float, nullable=False)
    status = Column(String, default=PaymentStatus.pending.value, nullable=False)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    user = relationship("User", back_populates="payments")
    trip = relationship("Trip", back_populates="payment")


# ---------------------------------------------------------------------------
# PYDANTIC SCHEMAS (API request/response shapes)
# ---------------------------------------------------------------------------

class UserCreate(BaseModel):
    email: EmailStr
    phone: str
    home_address: Optional[str] = None


class UserOut(BaseModel):
    id: int
    email: EmailStr
    phone: str
    home_address: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


class RouteCreate(BaseModel):
    origin: str
    destination: str
    distance_miles: Optional[float] = None
    priority_rank: int = 100


class RouteOut(BaseModel):
    id: int
    origin: str
    destination: str
    distance_miles: Optional[float] = None
    priority_rank: int

    class Config:
        from_attributes = True


class VehicleOut(BaseModel):
    id: int
    driver_id: Optional[str] = None
    route_id: Optional[int] = None
    capacity: int
    status: str
    gps_lat: Optional[float] = None
    gps_lng: Optional[float] = None

    class Config:
        from_attributes = True


class TripCreate(BaseModel):
    user_id: int
    vehicle_id: Optional[int] = None
    origin_address: Optional[str] = None
    destination_work_address: Optional[str] = None
    subway_line_context: Optional[str] = None
    fare_amount: float = 6.00


class TripOut(BaseModel):
    id: int
    user_id: int
    vehicle_id: Optional[int] = None
    origin_address: Optional[str] = None
    destination_work_address: Optional[str] = None
    door_to_desk_minutes: Optional[float] = None
    fare_amount: float
    status: str
    created_at: datetime

    class Config:
        from_attributes = True


class PaymentOut(BaseModel):
    id: int
    user_id: int
    trip_id: int
    amount: float
    status: str
    created_at: datetime

    class Config:
        from_attributes = True