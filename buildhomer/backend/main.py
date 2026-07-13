import os
import asyncio
from pathlib import Path
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from dotenv import load_dotenv

load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), "..", ".env"))

from .db import check_connection, init_db, _is_configured, get_supabase_client
from .routes.auth import router as auth_router
from .routes.trips import router as trips_router
from .routes.payments import router as payments_router
from .routes.driver import router as driver_router
from .routes.traffic import router as traffic_router

SECRET_KEY = os.getenv("SESSION_SECRET_KEY", "buildhomer-change-me-in-production")
ALLOWED_ORIGINS = os.getenv("ALLOWED_ORIGINS", "*").split(",")

# Built React app lives here after `npm run build`
DIST_DIR = Path(__file__).parent.parent.parent / "buildhomer-predictor" / "dist"

_failsafe_task: asyncio.Task | None = None


async def _failsafe_monitor_loop():
    from .agents.failsafe_agent import monitor_active_trips

    while True:
        await asyncio.sleep(120)
        if not _is_configured():
            continue
        try:
            sb = get_supabase_client()
            triggered = await monitor_active_trips(sb)
            if triggered:
                print(f"[failsafe] {len(triggered)} trip(s) escalated.")
        except Exception as e:
            print(f"[failsafe] monitor error: {e}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _failsafe_task
    print("Buildhomer API starting up...")

    db_ok = await check_connection()
    if db_ok:
        await init_db()
    else:
        print(
            "[startup] No database — API running in degraded mode. "
            "Set SUPABASE_URL and SUPABASE_KEY, then run schema.sql in Supabase SQL Editor."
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

# ── API routes — all under /api so the React frontend (baseURL: '/api') hits them ──
app.include_router(auth_router,     prefix="/api")
app.include_router(trips_router,    prefix="/api")
app.include_router(payments_router, prefix="/api")
app.include_router(driver_router,   prefix="/api")
app.include_router(traffic_router,  prefix="/api")


# ── Bare /auth/google/callback — registered BEFORE the SPA catch-all so the
#    backend handles the Google redirect even when the React build is live.
#    Google Cloud Console must list https://buildhomer.com/auth/google/callback
#    as an authorised redirect URI.
@app.get("/auth/google/callback", include_in_schema=False)
async def google_callback_root(
    request: Request,
    code: str,
    state: str,
):
    from .db import get_supabase_client
    from .routes.auth import _handle_google_callback
    sb = get_supabase_client()
    return await _handle_google_callback(request, code, state, sb)


@app.get("/health", tags=["health"])
async def health_check():
    db_ok = await check_connection()
    return {
        "status": "ok" if db_ok else "degraded",
        "database": "connected" if db_ok else "run schema.sql in Supabase SQL Editor",
        "service": "buildhomer",
    }


@app.get("/api", tags=["health"])
async def api_root():
    return {
        "service": "Buildhomer API",
        "version": "1.0.0",
        "status": "ok",
        "docs": "/docs",
    }


# ── Static file serving: React build in production, graceful no-op in dev ──
_DIST_READY = DIST_DIR.is_dir() and (DIST_DIR / "index.html").exists()

if _DIST_READY:
    _assets = DIST_DIR / "assets"
    if _assets.is_dir():
        app.mount("/assets", StaticFiles(directory=str(_assets)), name="vite-assets")

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon():
        f = DIST_DIR / "favicon.ico"
        return FileResponse(str(f)) if f.exists() else JSONResponse({}, status_code=404)

    @app.get("/", include_in_schema=False)
    async def serve_root():
        return FileResponse(str(DIST_DIR / "index.html"))

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str):
        """Return index.html for any non-API path so React Router works."""
        return FileResponse(str(DIST_DIR / "index.html"))
else:
    @app.get("/", tags=["health"])
    async def root():
        return {
            "service": "Buildhomer API",
            "version": "1.0.0",
            "status": "ok",
            "docs": "/docs",
            "note": "React build not found — run: npm --prefix buildhomer-predictor run build",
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
