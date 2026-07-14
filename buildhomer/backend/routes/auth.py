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
GOOGLE_REDIRECT_URI = os.getenv(
    "GOOGLE_REDIRECT_URI", "https://buildhomer.com/auth/google/callback"
)

SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
]


def _client_config() -> dict:
    return {
        "web": {
            "client_id": GOOGLE_CLIENT_ID,
            "client_secret": GOOGLE_CLIENT_SECRET,
            "redirect_uris": [GOOGLE_REDIRECT_URI],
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
async def google_oauth_status():
    """Check whether Google OAuth credentials are configured."""
    configured = bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET)
    return {
        "configured": configured,
        "redirect_uri": GOOGLE_REDIRECT_URI,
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
    flow = Flow.from_client_config(
        _client_config(), scopes=SCOPES, redirect_uri=GOOGLE_REDIRECT_URI
    )
    auth_url, state = flow.authorization_url(
        access_type="offline", include_granted_scopes="true", prompt="consent"
    )
    request.session["oauth_state"] = state
    return {"auth_url": auth_url}


async def _handle_google_callback(
    request: Request,
    code: str,
    state: str,
    sb: Client,
) -> RedirectResponse:
    """Core callback logic — uses httpx directly to avoid blocking sync calls."""
    import httpx

    # Exchange code for tokens via httpx (fully async, no google-auth-oauthlib blocking)
    async with httpx.AsyncClient() as client:
        try:
            token_resp = await client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "code": code,
                    "client_id": GOOGLE_CLIENT_ID,
                    "client_secret": GOOGLE_CLIENT_SECRET,
                    "redirect_uri": GOOGLE_REDIRECT_URI,
                    "grant_type": "authorization_code",
                },
            )
            token_resp.raise_for_status()
            tokens = token_resp.json()
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Token exchange failed: {e}")

        access_token = tokens.get("access_token")
        if not access_token:
            raise HTTPException(status_code=400, detail="No access token returned by Google.")

        try:
            userinfo_resp = await client.get(
                "https://www.googleapis.com/oauth2/v2/userinfo",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            userinfo_resp.raise_for_status()
            userinfo = userinfo_resp.json()
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Failed to fetch user info: {e}")

    email = userinfo.get("email")
    if not email:
        raise HTTPException(status_code=400, detail="Could not retrieve email from Google.")

    # Store minimal session — Supabase may be unavailable, don't crash on it
    request.session["user_email"] = email
    request.session["user_name"] = userinfo.get("name", "")
    request.session["user_picture"] = userinfo.get("picture", "")

    try:
        now_iso = datetime.now(tz=timezone.utc).isoformat()
        resp = sb.table("users").select("*").eq("email", email).limit(1).execute()
        existing = resp.data[0] if resp.data else None

        if existing:
            update_data: dict = {
                "google_oauth_token": access_token,
                "updated_at": now_iso,
            }
            refresh_token = tokens.get("refresh_token")
            if refresh_token:
                update_data["google_refresh_token"] = refresh_token
            if userinfo.get("name"):
                update_data["full_name"] = userinfo["name"]
            sb.table("users").update(update_data).eq("id", existing["id"]).execute()
            request.session["user_id"] = existing["id"]
        else:
            insert_resp = sb.table("users").insert({
                "email": email,
                "full_name": userinfo.get("name"),
                "role": "rider",
                "google_oauth_token": access_token,
                "google_refresh_token": tokens.get("refresh_token"),
            }).execute()
            request.session["user_id"] = insert_resp.data[0]["id"]
    except Exception:
        # DB unavailable — session still has email/name so /api/auth/me will work
        pass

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
    # Try DB first; fall back to session-only data (works when Supabase is unavailable)
    user_id = request.session.get("user_id")
    session_email = request.session.get("user_email")

    if not user_id and not session_email:
        raise HTTPException(status_code=401, detail="Not authenticated.")

    if user_id:
        try:
            resp = sb.table("users").select("*").eq("id", user_id).limit(1).execute()
            user = resp.data[0] if resp.data else None
            if user:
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
        except Exception:
            pass

    # Fallback: return what we have from the session
    if not session_email:
        raise HTTPException(status_code=401, detail="Not authenticated.")

    return UserResponse(
        id=user_id or "session-only",
        email=session_email,
        full_name=request.session.get("user_name") or None,
        phone_number=None,
        role="rider",
        home_address=None,
        work_address=None,
        subway_line_preference=None,
        created_at=datetime.now(tz=timezone.utc).isoformat(),
    )


@router.post("/logout")
async def logout(request: Request):
    request.session.clear()
    return {"message": "Logged out."}
