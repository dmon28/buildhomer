import os
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
from sqlalchemy import text
from dotenv import load_dotenv
from backend.models import Base

load_dotenv()

SUPABASE_URL = os.getenv("SUPABASE_URL", "")
SUPABASE_KEY = os.getenv("SUPABASE_KEY", "")
SUPABASE_DB_PASSWORD = os.getenv("SUPABASE_DB_PASSWORD", "")

_raw = SUPABASE_URL.replace("https://", "").replace("http://", "")
_project_id = _raw.split(".")[0] if "." in _raw else _raw

DATABASE_URL = (
    f"postgresql+asyncpg://postgres:{SUPABASE_DB_PASSWORD}"
    f"@db.{_project_id}.supabase.co:5432/postgres"
)

engine = create_async_engine(
    DATABASE_URL,
    echo=False,
    pool_size=10,
    max_overflow=20,
    pool_pre_ping=True,
)

AsyncSessionLocal = sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db():
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    print("Database tables created successfully.")


async def check_connection():
    try:
        async with AsyncSessionLocal() as session:
            result = await session.execute(text("SELECT 1"))
            print(f"Supabase connection OK: {result.scalar()}")
            return True
    except Exception as e:
        print(f"Supabase connection FAILED: {e}")
        return False


if __name__ == "__main__":
    import asyncio
    asyncio.run(check_connection())
    asyncio.run(init_db())
