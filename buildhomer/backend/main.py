import os
import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.sessions import SessionMiddleware
from dotenv import load_dotenv

load_dotenv()

from backend.db import init_db, check_connection
from backend.routes.auth import router as auth_router
from backend.routes.trips import router as trips_router
from backend.routes.payments import router as payments_router
from backend.routes.driver import router as driver_router

SECRET_KEY = os.getenv("SESSION_SECRET_KEY", "buildhomer-change-me-in-production")
ALLOWED_ORIGINS = os.getenv("ALLOWED_ORIGINS", "*").split(",")

_failsafe_task: asyncio.Task | None = None


async def _failsafe_monitor_loop():
    from backend.db import AsyncSessionLocal
    from backend.agents.failsafe_agent import monitor_active_trips

    while True:
        try:
            async with AsyncSessionLocal() as db:
                triggered = await monitor_active_trips(db)
                if triggered:
                    print(f"Failsafe monitor: {len(triggered)} trips triggered.")
        except Exception as e:
            print(f"Failsafe monitor error: {e}")
        await asyncio.sleep(120)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _failsafe_task
    print("Buildhomer API starting up...")
    db_ok = await check_connection()
    if db_ok:
        try:
            await init_db()
            print("Database tables ready.")
        except Exception as e:
            print(f"WARNING: init_db failed (run with valid SUPABASE credentials): {e}")
    else:
        print("WARNING: Database not connected. Set SUPABASE_URL/KEY/DB_PASSWORD in .env to enable persistence.")

    _failsafe_task = asyncio.create_task(_failsafe_monitor_loop())
    print("Failsafe monitor started.")

    yield

    if _failsafe_task:
        _failsafe_task.cancel()
        try:
            await _failsafe_task
        except asyncio.CancelledError:
            pass
    print("Buildhomer API shut down.")


app = FastAPI(
    title="Buildhomer API",
    description=(
        "Commuter van dispatch platform with embedded real estate data capture. "
        "Every trip logs origin_address, destination_work_address, pickup_time, "
        "dropoff_time, and subway_line_context."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    SessionMiddleware,
    secret_key=SECRET_KEY,
    session_cookie="buildhomer_session",
    https_only=os.getenv("ENVIRONMENT", "development") == "production",
    same_site="lax",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(trips_router)
app.include_router(payments_router)
app.include_router(driver_router)


@app.get("/", tags=["health"])
async def root():
    return {
        "service": "Buildhomer API",
        "version": "1.0.0",
        "status": "ok",
        "docs": "/docs",
    }


@app.get("/health", tags=["health"])
async def health_check():
    from backend.db import check_connection
    db_ok = await check_connection()
    return {
        "status": "ok" if db_ok else "degraded",
        "database": "connected" if db_ok else "unreachable",
        "service": "buildhomer",
    }


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    print(f"Unhandled exception on {request.url}: {exc}")
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "Internal server error. Please try again."},
    )
