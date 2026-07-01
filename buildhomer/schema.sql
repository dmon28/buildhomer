-- Buildhomer database schema
-- Run this in the Supabase SQL Editor: https://supabase.com/dashboard/project/_/sql

-- Extensions
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- Enums
DO $$ BEGIN
    CREATE TYPE user_role AS ENUM ('rider', 'driver', 'admin');
EXCEPTION WHEN duplicate_object THEN null; END $$;

DO $$ BEGIN
    CREATE TYPE trip_status AS ENUM ('pending', 'booked', 'in_progress', 'completed', 'cancelled', 'failsafe_triggered');
EXCEPTION WHEN duplicate_object THEN null; END $$;

DO $$ BEGIN
    CREATE TYPE payment_status AS ENUM ('pending', 'paid', 'failed', 'refunded');
EXCEPTION WHEN duplicate_object THEN null; END $$;

DO $$ BEGIN
    CREATE TYPE vehicle_status AS ENUM ('available', 'en_route', 'full', 'offline');
EXCEPTION WHEN duplicate_object THEN null; END $$;

-- Users
CREATE TABLE IF NOT EXISTS users (
    id               UUID         PRIMARY KEY DEFAULT uuid_generate_v4(),
    email            TEXT         UNIQUE NOT NULL,
    phone_number     TEXT         UNIQUE,
    full_name        TEXT,
    role             user_role    NOT NULL DEFAULT 'rider',
    google_oauth_token    TEXT,
    google_refresh_token  TEXT,
    home_address     TEXT,
    work_address     TEXT,
    preferred_pickup_time TEXT,
    subway_line_preference TEXT,
    is_active        BOOLEAN      DEFAULT TRUE,
    created_at       TIMESTAMPTZ  DEFAULT NOW(),
    updated_at       TIMESTAMPTZ  DEFAULT NOW()
);

-- Routes
CREATE TABLE IF NOT EXISTS routes (
    id                          UUID    PRIMARY KEY DEFAULT uuid_generate_v4(),
    name                        TEXT    NOT NULL,
    origin_neighborhood         TEXT    NOT NULL,
    destination_neighborhood    TEXT    NOT NULL,
    origin_lat                  FLOAT   NOT NULL,
    origin_lng                  FLOAT   NOT NULL,
    destination_lat             FLOAT   NOT NULL,
    destination_lng             FLOAT   NOT NULL,
    subway_lines                TEXT,
    estimated_duration_minutes  INTEGER DEFAULT 30,
    fare_cents                  INTEGER DEFAULT 600,
    is_active                   BOOLEAN DEFAULT TRUE,
    created_at                  TIMESTAMPTZ DEFAULT NOW()
);

-- Vehicles
CREATE TABLE IF NOT EXISTS vehicles (
    id               UUID           PRIMARY KEY DEFAULT uuid_generate_v4(),
    driver_id        UUID           UNIQUE REFERENCES users(id),
    license_plate    TEXT           UNIQUE NOT NULL,
    van_number       TEXT           UNIQUE NOT NULL,
    capacity         INTEGER        DEFAULT 14,
    current_capacity INTEGER        DEFAULT 0,
    status           vehicle_status DEFAULT 'offline',
    current_lat      FLOAT,
    current_lng      FLOAT,
    current_route_id UUID           REFERENCES routes(id),
    last_gps_update  TIMESTAMPTZ,
    created_at       TIMESTAMPTZ    DEFAULT NOW()
);

-- Trips
CREATE TABLE IF NOT EXISTS trips (
    id                      UUID           PRIMARY KEY DEFAULT uuid_generate_v4(),
    rider_id                UUID           NOT NULL REFERENCES users(id),
    driver_id               UUID           REFERENCES users(id),
    vehicle_id              UUID           REFERENCES vehicles(id),
    route_id                UUID           NOT NULL REFERENCES routes(id),
    status                  trip_status    DEFAULT 'pending',
    payment_status          payment_status DEFAULT 'pending',
    payment_method_id       TEXT,
    payment_provider_ref    TEXT,
    fare_cents              INTEGER        DEFAULT 600,
    origin_address          TEXT           NOT NULL,
    destination_work_address TEXT          NOT NULL,
    pickup_lat              FLOAT,
    pickup_lng              FLOAT,
    dropoff_lat             FLOAT,
    dropoff_lng             FLOAT,
    scheduled_pickup_time   TIMESTAMPTZ    NOT NULL,
    actual_pickup_time      TIMESTAMPTZ,
    actual_dropoff_time     TIMESTAMPTZ,
    estimated_arrival_time  TIMESTAMPTZ,
    subway_line_context     TEXT,
    mta_disruption_detected BOOLEAN        DEFAULT FALSE,
    failsafe_triggered      BOOLEAN        DEFAULT FALSE,
    failsafe_provider       TEXT,
    failsafe_ref            TEXT,
    calendar_event_id       TEXT,
    calendar_event_time     TIMESTAMPTZ,
    urgency_score           FLOAT          DEFAULT 0.0,
    notes                   TEXT,
    created_at              TIMESTAMPTZ    DEFAULT NOW(),
    updated_at              TIMESTAMPTZ    DEFAULT NOW()
);

-- Payments
CREATE TABLE IF NOT EXISTS payments (
    id                  UUID           PRIMARY KEY DEFAULT uuid_generate_v4(),
    trip_id             UUID           UNIQUE REFERENCES trips(id),
    rider_id            UUID           REFERENCES users(id),
    provider            TEXT           DEFAULT 'dodo',
    provider_payment_id TEXT           UNIQUE,
    provider_event_id   TEXT,
    amount_cents        INTEGER        DEFAULT 600,
    currency            TEXT           DEFAULT 'USD',
    status              payment_status DEFAULT 'pending',
    webhook_payload     TEXT,
    created_at          TIMESTAMPTZ    DEFAULT NOW(),
    updated_at          TIMESTAMPTZ    DEFAULT NOW()
);

-- Indexes for common query patterns
CREATE INDEX IF NOT EXISTS idx_trips_rider_id    ON trips(rider_id);
CREATE INDEX IF NOT EXISTS idx_trips_status      ON trips(status);
CREATE INDEX IF NOT EXISTS idx_trips_vehicle_id  ON trips(vehicle_id);
CREATE INDEX IF NOT EXISTS idx_vehicles_status   ON vehicles(status);
CREATE INDEX IF NOT EXISTS idx_vehicles_route    ON vehicles(current_route_id);

-- Disable RLS for development (enable and add policies before going to production)
ALTER TABLE users    DISABLE ROW LEVEL SECURITY;
ALTER TABLE routes   DISABLE ROW LEVEL SECURITY;
ALTER TABLE vehicles DISABLE ROW LEVEL SECURITY;
ALTER TABLE trips    DISABLE ROW LEVEL SECURITY;
ALTER TABLE payments DISABLE ROW LEVEL SECURITY;

-- Seed: default Astoria → Midtown route
INSERT INTO routes (name, origin_neighborhood, destination_neighborhood,
    origin_lat, origin_lng, destination_lat, destination_lng,
    subway_lines, estimated_duration_minutes, fare_cents, is_active)
VALUES (
    'Astoria → Midtown',
    'Astoria, Queens',
    'Midtown Manhattan',
    40.7721, -73.9303,
    40.7549, -73.9840,
    'N,W',
    35, 600, TRUE
) ON CONFLICT DO NOTHING;
