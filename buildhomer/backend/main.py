import os
import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.sessions import SessionMiddleware
from dotenv import load_dotenv

load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), "..", ".env"))

from .db import check_connection, init_db
from .routes.auth import router as auth_router
from .routes.trips import router as trips_router
from .routes.payments import router as payments_router
from .routes.driver import router as driver_router
from .routes.traffic import router as traffic_router

SECRET_KEY = os.getenv("SESSION_SECRET_KEY", "buildhomer-change-me-in-production")
ALLOWED_ORIGINS = os.getenv("ALLOWED_ORIGINS", "*").split(",")

_failsafe_task: asyncio.Task | None = None
_db_available: bool = False


async def _failsafe_monitor_loop():
    from .db import _is_configured, _get_session_local
    from .agents.failsafe_agent import monitor_active_trips

    while True:
        await asyncio.sleep(120)
        if not _is_configured():
            continue
        try:
            SessionLocal = _get_session_local()
            async with SessionLocal() as db:
                triggered = await monitor_active_trips(db)
                if triggered:
                    print(f"[failsafe] {len(triggered)} trip(s) escalated.")
        except Exception as e:
            print(f"[failsafe] monitor error: {e}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _failsafe_task, _db_available
    print("Buildhomer API starting up...")

    _db_available = await check_connection()
    if _db_available:
        try:
            await init_db()
            print("Database tables ready.")
        except Exception as e:
            print(f"[startup] init_db warning: {e}")
    else:
        print(
            "[startup] No database — API running in degraded mode. "
            "Fill in buildhomer/.env to enable persistence."
        )

    _failsafe_task = asyncio.create_task(_failsafe_monitor_loop())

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
app.include_router(traffic_router)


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
    from .db import check_connection as _check
    db_ok = await _check()
    return {
        "status": "ok" if db_ok else "degraded",
        "database": "connected" if db_ok else "unconfigured — set SUPABASE_* in buildhomer/.env",
        "service": "buildhomer",
    }


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    from fastapi import HTTPException as _HTTPEx
    if isinstance(exc, _HTTPEx):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
    print(f"[error] {request.method} {request.url}: {exc}")
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "Internal server error."},
    )
