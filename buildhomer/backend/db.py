import os
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
from sqlalchemy import text
from dotenv import load_dotenv

load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), "..", ".env"))

SUPABASE_URL = os.getenv("SUPABASE_URL", "")
SUPABASE_KEY = os.getenv("SUPABASE_KEY", "")
SUPABASE_DB_PASSWORD = os.getenv("SUPABASE_DB_PASSWORD", "")

_PLACEHOLDER_MARKERS = {"YOUR_PROJECT_ID", "YOUR_", "your_", "example", ""}


def _is_configured() -> bool:
    if not SUPABASE_URL or not SUPABASE_DB_PASSWORD:
        return False
    for marker in _PLACEHOLDER_MARKERS:
        if marker and marker in SUPABASE_URL:
            return False
    return True


def _build_database_url() -> str:
    raw = SUPABASE_URL.replace("https://", "").replace("http://", "")
    project_id = raw.split(".")[0] if "." in raw else raw
    return (
        f"postgresql+asyncpg://postgres:{SUPABASE_DB_PASSWORD}"
        f"@db.{project_id}.supabase.co:5432/postgres"
    )


_engine = None
_SessionLocal = None


def _get_engine():
    global _engine
    if _engine is None:
        if not _is_configured():
            raise RuntimeError(
                "Database not configured. "
                "Set SUPABASE_URL, SUPABASE_KEY, and SUPABASE_DB_PASSWORD in buildhomer/.env"
            )
        _engine = create_async_engine(
            _build_database_url(),
            echo=False,
            pool_size=10,
            max_overflow=20,
            pool_pre_ping=True,
        )
    return _engine


def _get_session_local():
    global _SessionLocal
    if _SessionLocal is None:
        _SessionLocal = sessionmaker(
            bind=_get_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
        )
    return _SessionLocal


class _LazySessionFactory:
    """Proxy that defers engine/session creation until first use."""
    def __call__(self, *args, **kwargs):
        return _get_session_local()(*args, **kwargs)

    def __aenter__(self):
        raise TypeError("Use 'async with AsyncSessionLocal() as session'")


AsyncSessionLocal = _LazySessionFactory()


async def get_db():
    SessionLocal = _get_session_local()
    async with SessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


async def init_db():
    from .models import Base
    engine = _get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    print("Database tables created successfully.")


async def check_connection() -> bool:
    if not _is_configured():
        print(
            "Database not configured — skipping connection check. "
            "Fill in SUPABASE_URL, SUPABASE_KEY, SUPABASE_DB_PASSWORD in buildhomer/.env"
        )
        return False
    try:
        SessionLocal = _get_session_local()
        async with SessionLocal() as session:
            result = await session.execute(text("SELECT 1"))
            print(f"Supabase connection OK: {result.scalar()}")
            return True
    except Exception as e:
        print(f"Supabase connection FAILED: {e}")
        return False


if __name__ == "__main__":
    import asyncio

    async def _main():
        ok = await check_connection()
        if ok:
            await init_db()

    asyncio.run(_main())
