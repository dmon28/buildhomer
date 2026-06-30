from sqlalchemy import Column, String, Float, DateTime, Boolean, Integer, ForeignKey, Text, Enum
from sqlalchemy.orm import relationship
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.dialects.postgresql import UUID
import uuid
import enum
from datetime import datetime

Base = declarative_base()


class UserRole(str, enum.Enum):
    rider = "rider"
    driver = "driver"
    admin = "admin"


class TripStatus(str, enum.Enum):
    pending = "pending"
    booked = "booked"
    in_progress = "in_progress"
    completed = "completed"
    cancelled = "cancelled"
    failsafe_triggered = "failsafe_triggered"


class PaymentStatus(str, enum.Enum):
    pending = "pending"
    paid = "paid"
    failed = "failed"
    refunded = "refunded"


class VehicleStatus(str, enum.Enum):
    available = "available"
    en_route = "en_route"
    full = "full"
    offline = "offline"


class User(Base):
    __tablename__ = "users"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email = Column(String, unique=True, nullable=False, index=True)
    phone_number = Column(String, unique=True, nullable=True)
    full_name = Column(String, nullable=True)
    role = Column(Enum(UserRole), default=UserRole.rider, nullable=False)
    google_oauth_token = Column(Text, nullable=True)
    google_refresh_token = Column(Text, nullable=True)
    home_address = Column(String, nullable=True)
    work_address = Column(String, nullable=True)
    preferred_pickup_time = Column(String, nullable=True)
    subway_line_preference = Column(String, nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    trips = relationship("Trip", back_populates="rider", foreign_keys="Trip.rider_id")
    driven_trips = relationship("Trip", back_populates="driver", foreign_keys="Trip.driver_id")
    vehicle = relationship("Vehicle", back_populates="driver", uselist=False)


class Vehicle(Base):
    __tablename__ = "vehicles"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    driver_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), unique=True)
    license_plate = Column(String, unique=True, nullable=False)
    van_number = Column(String, unique=True, nullable=False)
    capacity = Column(Integer, default=14)
    current_capacity = Column(Integer, default=0)
    status = Column(Enum(VehicleStatus), default=VehicleStatus.offline)
    current_lat = Column(Float, nullable=True)
    current_lng = Column(Float, nullable=True)
    current_route_id = Column(UUID(as_uuid=True), ForeignKey("routes.id"), nullable=True)
    last_gps_update = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    driver = relationship("User", back_populates="vehicle")
    current_route = relationship("Route", back_populates="vehicles")
    trips = relationship("Trip", back_populates="vehicle")


class Route(Base):
    __tablename__ = "routes"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String, nullable=False)
    origin_neighborhood = Column(String, nullable=False)
    destination_neighborhood = Column(String, nullable=False)
    origin_lat = Column(Float, nullable=False)
    origin_lng = Column(Float, nullable=False)
    destination_lat = Column(Float, nullable=False)
    destination_lng = Column(Float, nullable=False)
    subway_lines = Column(String, nullable=True)
    estimated_duration_minutes = Column(Integer, default=30)
    fare_cents = Column(Integer, default=600)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    vehicles = relationship("Vehicle", back_populates="current_route")
    trips = relationship("Trip", back_populates="route")


class Trip(Base):
    __tablename__ = "trips"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    rider_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    driver_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    vehicle_id = Column(UUID(as_uuid=True), ForeignKey("vehicles.id"), nullable=True)
    route_id = Column(UUID(as_uuid=True), ForeignKey("routes.id"), nullable=False)

    status = Column(Enum(TripStatus), default=TripStatus.pending)
    payment_status = Column(Enum(PaymentStatus), default=PaymentStatus.pending)
    payment_method_id = Column(String, nullable=True)
    payment_provider_ref = Column(String, nullable=True)
    fare_cents = Column(Integer, default=600)

    origin_address = Column(String, nullable=False)
    destination_work_address = Column(String, nullable=False)
    pickup_lat = Column(Float, nullable=True)
    pickup_lng = Column(Float, nullable=True)
    dropoff_lat = Column(Float, nullable=True)
    dropoff_lng = Column(Float, nullable=True)

    scheduled_pickup_time = Column(DateTime, nullable=False)
    actual_pickup_time = Column(DateTime, nullable=True)
    actual_dropoff_time = Column(DateTime, nullable=True)
    estimated_arrival_time = Column(DateTime, nullable=True)

    subway_line_context = Column(String, nullable=True)
    mta_disruption_detected = Column(Boolean, default=False)
    failsafe_triggered = Column(Boolean, default=False)
    failsafe_provider = Column(String, nullable=True)
    failsafe_ref = Column(String, nullable=True)

    calendar_event_id = Column(String, nullable=True)
    calendar_event_time = Column(DateTime, nullable=True)
    urgency_score = Column(Float, default=0.0)

    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    rider = relationship("User", back_populates="trips", foreign_keys=[rider_id])
    driver = relationship("User", back_populates="driven_trips", foreign_keys=[driver_id])
    vehicle = relationship("Vehicle", back_populates="trips")
    route = relationship("Route", back_populates="trips")
    payment = relationship("Payment", back_populates="trip", uselist=False)


class Payment(Base):
    __tablename__ = "payments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    trip_id = Column(UUID(as_uuid=True), ForeignKey("trips.id"), unique=True)
    rider_id = Column(UUID(as_uuid=True), ForeignKey("users.id"))
    provider = Column(String, default="dodo")
    provider_payment_id = Column(String, nullable=True, unique=True)
    provider_event_id = Column(String, nullable=True)
    amount_cents = Column(Integer, default=600)
    currency = Column(String, default="USD")
    status = Column(Enum(PaymentStatus), default=PaymentStatus.pending)
    webhook_payload = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    trip = relationship("Trip", back_populates="payment")
    rider = relationship("User")
