import os
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from supabase import Client
from ..db import get_supabase

router = APIRouter(prefix="/auth", tags=["auth"])

# Accept both naming conventions; GOOGLE_OAUTH_CLIENT_ID is preferred
GOOGLE_CLIENT_ID = (
    os.getenv("GOOGLE_OAUTH_CLIENT_ID")
    or os.getenv("GOOGLE_CLIENT_ID", "")
)
GOOGLE_CLIENT_SECRET = (
    os.getenv("GOOGLE_OAUTH_CLIENT_SECRET")
    or os.getenv("GOOGLE_CLIENT_SECRET", "")
)
# Redirect URI registered in Google Cloud Console — must match exactly
GOOGLE_REDIRECT_URI_PROD = os.getenv(
    "GOOGLE_REDIRECT_URI", "https://buildhomer.com/auth/google/callback"
)

SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
]


def _resolve_redirect_uri(request) -> str:
    """Pick the right redirect URI based on where the request came from.

    In production (buildhomer.com / buildhomer.replit.app) use the canonical URI.
    In dev (*.replit.dev / localhost) use the same host so the callback reaches
    this dev server directly — no need to deploy just to test the flow.
    """
    origin = (
        request.headers.get("origin")
        or request.headers.get("referer")
        or ""
    )
    host = str(request.base_url.hostname or "")

    is_dev = (
        "replit.dev" in origin
        or "replit.dev" in host
        or "localhost" in host
        or "127.0.0.1" in host
    )

    if is_dev:
        # Build redirect URI that points back to THIS dev server
        base = str(request.base_url).rstrip("/")
        # base_url comes from the internal proxy — swap to the public dev domain
        dev_domain = os.getenv("REPLIT_DEV_DOMAIN", "")
        if dev_domain:
            return f"https://{dev_domain}/auth/google/callback"
        return f"{base}/auth/google/callback"

    return GOOGLE_REDIRECT_URI_PROD


def _client_config(redirect_uri: str) -> dict:
    return {
        "web": {
            "client_id": GOOGLE_CLIENT_ID,
            "client_secret": GOOGLE_CLIENT_SECRET,
            "redirect_uris": [redirect_uri],
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    }


class PhoneUpdateRequest(BaseModel):
    phone_number: str
    home_address: str | None = None
    work_address: str | None = None
    subway_line_preference: str | None = None


class UserResponse(BaseModel):
    id: str
    email: str
    full_name: str | None
    phone_number: str | None
    role: str
    home_address: str | None
    work_address: str | None
    subway_line_preference: str | None
    created_at: str


@router.get("/google/status", tags=["auth"])
async def google_oauth_status(request: Request):
    """Check whether Google OAuth credentials are configured."""
    configured = bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET)
    redirect_uri = _resolve_redirect_uri(request)
    return {
        "configured": configured,
        "redirect_uri": redirect_uri,
        "message": (
            "Google OAuth is ready."
            if configured
            else "Set GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET secrets in Replit."
        ),
    }


@router.get("/google/login")
async def google_login(request: Request):
    if not GOOGLE_CLIENT_ID or not GOOGLE_CLIENT_SECRET:
        raise HTTPException(
            status_code=503,
            detail="Google OAuth not configured. Set GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET.",
        )
    from google_auth_oauthlib.flow import Flow
    redirect_uri = _resolve_redirect_uri(request)
    flow = Flow.from_client_config(
        _client_config(redirect_uri), scopes=SCOPES, redirect_uri=redirect_uri
    )
    auth_url, state = flow.authorization_url(
        access_type="offline", include_granted_scopes="true", prompt="consent"
    )
    request.session["oauth_state"] = state
    request.session["oauth_redirect_uri"] = redirect_uri
    return {"auth_url": auth_url}


async def _handle_google_callback(
    request: Request,
    code: str,
    state: str,
    sb: Client,
) -> RedirectResponse:
    """Core callback logic — shared between /auth/google/callback and /api/auth/google/callback."""
    from google_auth_oauthlib.flow import Flow

    # Use the redirect_uri that was stored when the login was initiated
    redirect_uri = request.session.get("oauth_redirect_uri") or _resolve_redirect_uri(request)
    flow = Flow.from_client_config(
        _client_config(redirect_uri), scopes=SCOPES, redirect_uri=redirect_uri
    )
    try:
        flow.fetch_token(code=code)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"OAuth token exchange failed: {e}")

    credentials = flow.credentials

    import httpx
    async with httpx.AsyncClient() as client:
        userinfo_resp = await client.get(
            "https://www.googleapis.com/oauth2/v2/userinfo",
            headers={"Authorization": f"Bearer {credentials.token}"},
        )
        userinfo_resp.raise_for_status()
        userinfo = userinfo_resp.json()

    email = userinfo.get("email")
    if not email:
        raise HTTPException(status_code=400, detail="Could not retrieve email from Google.")

    resp = sb.table("users").select("*").eq("email", email).limit(1).execute()
    existing = resp.data[0] if resp.data else None
    now_iso = datetime.now(tz=timezone.utc).isoformat()

    if existing:
        update_data: dict = {
            "google_oauth_token": credentials.token,
            "updated_at": now_iso,
        }
        if credentials.refresh_token:
            update_data["google_refresh_token"] = credentials.refresh_token
        if userinfo.get("name"):
            update_data["full_name"] = userinfo["name"]
        sb.table("users").update(update_data).eq("id", existing["id"]).execute()
        user_id = existing["id"]
    else:
        insert_resp = sb.table("users").insert({
            "email": email,
            "full_name": userinfo.get("name"),
            "role": "rider",
            "google_oauth_token": credentials.token,
            "google_refresh_token": credentials.refresh_token,
        }).execute()
        user_id = insert_resp.data[0]["id"]

    request.session["user_id"] = user_id
    return RedirectResponse(url="/?login=success", status_code=302)


@router.get("/google/callback")
async def google_callback(
    request: Request,
    code: str,
    state: str,
    sb: Client = Depends(get_supabase),
):
    return await _handle_google_callback(request, code, state, sb)


@router.post("/phone", response_model=UserResponse)
async def update_phone(
    request: Request,
    body: PhoneUpdateRequest,
    sb: Client = Depends(get_supabase),
):
    user_id = request.session.get("user_id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated.")

    resp = sb.table("users").select("*").eq("id", user_id).limit(1).execute()
    user = resp.data[0] if resp.data else None
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    dup = sb.table("users").select("id").eq("phone_number", body.phone_number).limit(1).execute()
    if dup.data and dup.data[0]["id"] != user_id:
        raise HTTPException(status_code=409, detail="Phone number already registered.")

    update_data: dict = {
        "phone_number": body.phone_number,
        "updated_at": datetime.now(tz=timezone.utc).isoformat(),
    }
    if body.home_address:
        update_data["home_address"] = body.home_address
    if body.work_address:
        update_data["work_address"] = body.work_address
    if body.subway_line_preference:
        update_data["subway_line_preference"] = body.subway_line_preference

    updated = sb.table("users").update(update_data).eq("id", user_id).execute()
    u = updated.data[0]
    return UserResponse(
        id=u["id"],
        email=u["email"],
        full_name=u.get("full_name"),
        phone_number=u.get("phone_number"),
        role=u.get("role", "rider"),
        home_address=u.get("home_address"),
        work_address=u.get("work_address"),
        subway_line_preference=u.get("subway_line_preference"),
        created_at=u["created_at"],
    )


@router.get("/me", response_model=UserResponse)
async def get_me(request: Request, sb: Client = Depends(get_supabase)):
    user_id = request.session.get("user_id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated.")

    resp = sb.table("users").select("*").eq("id", user_id).limit(1).execute()
    user = resp.data[0] if resp.data else None
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    return UserResponse(
        id=user["id"],
        email=user["email"],
        full_name=user.get("full_name"),
        phone_number=user.get("phone_number"),
        role=user.get("role", "rider"),
        home_address=user.get("home_address"),
        work_address=user.get("work_address"),
        subway_line_preference=user.get("subway_line_preference"),
        created_at=user["created_at"],
    )


@router.post("/logout")
async def logout(request: Request):
    request.session.clear()
    return {"message": "Logged out."}
