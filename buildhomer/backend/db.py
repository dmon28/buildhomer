import os
from supabase import create_client, Client
from dotenv import load_dotenv

load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), "..", ".env"))

SUPABASE_URL = os.getenv("SUPABASE_URL", "")
SUPABASE_KEY = os.getenv("SUPABASE_KEY", "")
SUPABASE_SERVICE_KEY = os.getenv("SUPABASE_SERVICE_KEY", "")

_PLACEHOLDER_MARKERS = {"YOUR_PROJECT_ID", "YOUR_", "your_", "example", ""}

_client: Client | None = None
_admin_client: Client | None = None


def _is_configured() -> bool:
    if not SUPABASE_URL or not SUPABASE_KEY:
        return False
    for marker in _PLACEHOLDER_MARKERS:
        if marker and marker in SUPABASE_URL:
            return False
    return "supabase.co" in SUPABASE_URL


def get_supabase_client() -> Client:
    global _client
    if _client is None:
        if not _is_configured():
            raise RuntimeError(
                "Supabase not configured. Set SUPABASE_URL and SUPABASE_KEY."
            )
        _client = create_client(SUPABASE_URL, SUPABASE_KEY)
    return _client


def get_admin_client() -> Client:
    """Returns a client using the service_role key (bypasses RLS).
    Falls back to anon key if SUPABASE_SERVICE_KEY is not set."""
    global _admin_client
    if _admin_client is None:
        if not _is_configured():
            raise RuntimeError(
                "Supabase not configured. Set SUPABASE_URL and SUPABASE_KEY."
            )
        key = SUPABASE_SERVICE_KEY or SUPABASE_KEY
        _admin_client = create_client(SUPABASE_URL, key)
    return _admin_client


def get_supabase() -> Client:
    """FastAPI dependency — returns the supabase client."""
    return get_supabase_client()


async def check_connection() -> bool:
    if not _is_configured():
        print(
            "Supabase not configured — skipping connection check. "
            "Set SUPABASE_URL and SUPABASE_KEY."
        )
        return False
    try:
        client = get_supabase_client()
        client.table("users").select("id").limit(1).execute()
        print("Supabase connection OK.")
        return True
    except Exception as e:
        msg = str(e)
        if "PGRST205" in msg or "schema cache" in msg or "does not exist" in msg:
            print("Supabase connection OK (tables not yet created — run schema.sql).")
            return True
        print(f"Supabase connection FAILED: {e}")
        return False


async def init_db():
    """Tables are created via schema.sql in the Supabase SQL Editor.
    This function is a no-op placeholder."""
    print(
        "[init_db] Using Supabase REST API. "
        "Run buildhomer/schema.sql in your Supabase SQL Editor to create tables."
    )
