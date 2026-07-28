# Buildhomer 🚐

**Buildhomer** is a micro-transit platform for New York City that predicts subway delays in real time and dispatches commuter vans as a $6 flat-fare alternative when transit is unreliable.

🌐 **Live app:** [buildhomer.com](https://buildhomer.com)

---

## Features

- **Real-time delay prediction** — monitors MTA GTFS-RT feeds for the N, W, Q, R, 4, 5, 6, 7, L, A, C, and E lines
- **Drive vs. transit comparison** — weighs commute options using live Google Maps traffic data
- **AI dispatch agents** — calendar urgency scoring, traffic analysis, van assignment optimization, and an Uber for Business failsafe if a van runs late
- **Rider booking** — $6 flat fare collected via Dodo Payments with SMS/WhatsApp confirmations via Twilio
- **Driver tools** — GPS tracking, pickup/dropoff manifests, and vehicle registration
- **Google OAuth sign-in** — secure authentication with session management

---

## Tech Stack

| Layer | Technology |
|---|---|
| Frontend | React 18, Vite, React Router |
| Backend | FastAPI (Python), Uvicorn / Gunicorn |
| Database | PostgreSQL via Supabase |
| Cache | Redis |
| Auth | Google OAuth 2.0 |
| Payments | Dodo Payments |
| Notifications | Twilio (SMS + WhatsApp) |
| Routing | Google Maps Platform |
| Transit data | MTA GTFS-Realtime |
| AI | Replit LLM / Groq (provider-agnostic wrapper) |

---

## Prerequisites

- Python 3.11+
- Node.js 18+
- A [Supabase](https://supabase.com) project (PostgreSQL)
- API keys for: Google Maps, MTA GTFS-RT, Twilio, Dodo Payments, Google OAuth

---

## Local Setup

### 1. Clone the repo

```bash
git clone https://github.com/dmon28/buildhomer.git
cd buildhomer
```

### 2. Configure environment variables

```bash
cp buildhomer/.env.example buildhomer/.env
```

Open `buildhomer/.env` and fill in all required values (see [Environment Variables](#environment-variables) below).

### 3. Install backend dependencies

```bash
pip install -r buildhomer/requirements.txt
```

### 4. Install frontend dependencies

```bash
cd buildhomer-predictor
npm install
cd ..
```

---

## Running Locally

**Backend** (runs on port 8000):

```bash
python main.py
```

Or with auto-reload:

```bash
python -m uvicorn main:app --reload --reload-dir buildhomer --host 0.0.0.0 --port 8000
```

**Frontend** (runs on port 5000):

```bash
cd buildhomer-predictor
npm run dev
```

Then open [http://localhost:5000](http://localhost:5000) in your browser.

---

## Environment Variables

Copy `buildhomer/.env.example` to `buildhomer/.env` and set the following:

| Variable | Description |
|---|---|
| `SUPABASE_URL` | Your Supabase project URL |
| `SUPABASE_KEY` | Supabase anon/service key |
| `SUPABASE_DB_PASSWORD` | Supabase database password |
| `REPLIT_LLM_API_KEY` | Replit LLM API key (or set `LLM_FALLBACK_PROVIDER=groq`) |
| `TWILIO_ACCOUNT_SID` | Twilio account SID |
| `TWILIO_AUTH_TOKEN` | Twilio auth token |
| `TWILIO_PHONE_NUMBER` | Twilio SMS number |
| `TWILIO_WHATSAPP_NUMBER` | Twilio WhatsApp number |
| `DODO_API_KEY` | Dodo Payments API key |
| `DODO_API_SECRET` | Dodo Payments secret |
| `MTA_API_KEY` | MTA GTFS-Realtime API key |
| `GOOGLE_MAPS_API_KEY` | Google Maps Platform key |
| `GOOGLE_CLIENT_ID` | Google OAuth client ID |
| `GOOGLE_CLIENT_SECRET` | Google OAuth client secret |
| `GOOGLE_REDIRECT_URI` | OAuth callback URL (e.g. `http://localhost:8000/auth/google/callback`) |
| `UBER_FOR_BUSINESS_API_KEY` | Uber for Business API key |
| `SESSION_SECRET_KEY` | Random secret for session signing |

---

## Project Structure

```
buildhomer/                 # Python backend (FastAPI)
  backend/
    routes/                 # API route handlers (auth, predict, dispatch, etc.)
    models.py               # SQLAlchemy database models
    main.py                 # FastAPI app factory
buildhomer-predictor/       # React frontend (Vite)
  src/
    components/             # UI components (CommutePredictor, etc.)
main.py                     # Entry point — imports and re-exports the FastAPI app
```

---

## License

MIT
