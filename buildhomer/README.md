# Buildhomer MVP

Commuter van dispatch platform with embedded real estate data capture.

## Architecture

- **Backend**: FastAPI + PostgreSQL (Supabase) + Redis
- **AI**: Provider-agnostic LLM wrapper (Replit built-in / Groq fallback)
- **Payments**: Dodo Payments ($6.00 flat fare)
- **Notifications**: Twilio SMS/WhatsApp
- **Data Engine**: Every trip silently logs `origin_address`, `destination_work_address`, `pickup_time`, `dropoff_time`, `subway_line_context`

## Setup

### 1. Copy `.env.example` → `.env` and fill in all keys

```bash
cp .env.example .env
```

Required keys:
- `SUPABASE_URL`, `SUPABASE_KEY`, `SUPABASE_DB_PASSWORD`
- `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_PHONE_NUMBER`
- `DODO_API_KEY`, `DODO_API_SECRET`
- `MTA_API_KEY` (from api.mta.info)
- `GOOGLE_MAPS_API_KEY`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`
- `SESSION_SECRET_KEY` (random string)

### 2. Install dependencies

```bash
pip install -r requirements.txt
```

### 3. Run

```bash
cd buildhomer
python -m uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000
```

API docs: `http://localhost:8000/docs`

## Request Flow

```
07:00 AM: Calendar Agent detects 9 AM meeting at Grand Central
    ↓
Traffic Agent: N train stalled at Queensboro Plaza (MTA GTFS-RT)
    ↓
Dispatcher: Van #089 available, 22 min ETA to 31st & Ditmars
    ↓
Twilio SMS: "N train down. Van hitting your corner 8:05 AM. Reply '1' to book."
    ↓
User replies "1" → Dodo Payments charges $6.00
    ↓
Trip status → "booked", driver manifest updated, GPS link sent
    ↓
(if van > 7 min late) → Failsafe Agent calls Uber for Business
```

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/auth/google/login` | Google OAuth redirect URL |
| GET | `/auth/google/callback` | OAuth callback |
| POST | `/auth/phone` | Set phone + home/work address |
| GET | `/auth/me` | Current user profile |
| POST | `/trips/book` | Book a van trip |
| GET | `/trips/{id}` | Trip details + ETA |
| PATCH | `/trips/{id}/status` | Update trip status |
| POST | `/trips/analyze-commute` | MTA + Maps analysis |
| GET | `/trips/my/history` | Rider's trip history |
| POST | `/payments/webhook/dodo` | Dodo payment webhook |
| GET | `/payments/{trip_id}/status` | Payment status |
| POST | `/payments/{trip_id}/refund` | Request refund |
| POST | `/driver/vehicle` | Register van |
| PATCH | `/driver/gps` | GPS ping |
| PATCH | `/driver/status` | Van status update |
| GET | `/driver/manifest` | Pickup manifest (AI-optimized) |
| POST | `/driver/trip/{id}/pickup` | Mark rider picked up |
| POST | `/driver/trip/{id}/dropoff` | Mark rider dropped off |

## File Structure

```
buildhomer/
├── backend/
│   ├── main.py              FastAPI app, middleware, startup hooks
│   ├── models.py            User, Route, Vehicle, Trip, Payment
│   ├── db.py                Supabase async connection + session
│   ├── llm_client.py        Provider-agnostic LLM wrapper
│   ├── agents/
│   │   ├── calendar_agent.py    Google Calendar urgency scorer
│   │   ├── traffic_agent.py     MTA + Maps commute analyzer
│   │   ├── dispatcher_agent.py  Van assignment + route optimizer
│   │   └── failsafe_agent.py    Uber fallback (>7 min late)
│   ├── routes/
│   │   ├── auth.py          Google OAuth + phone onboarding
│   │   ├── trips.py         Trip booking, status, history
│   │   ├── payments.py      Dodo webhook + refunds
│   │   └── driver.py        Driver GPS, manifest, pickup/dropoff
│   └── utils/
│       ├── mta_client.py    GTFS-Realtime parser (L/N/W/4/5/6)
│       ├── dodo_handler.py  Dodo Payments intent + refund
│       └── twilio_handler.py SMS/WhatsApp notifications
├── .env.example
├── requirements.txt
└── README.md
```
