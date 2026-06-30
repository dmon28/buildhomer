import os
import json
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, EmailStr
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from backend.db import get_db
from backend.models import User, UserRole

router = APIRouter(prefix="/auth", tags=["auth"])

GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")
GOOGLE_REDIRECT_URI = os.getenv("GOOGLE_REDIRECT_URI", "http://localhost:8000/auth/google/callback")

SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
    "https://www.googleapis.com/auth/calendar.readonly",
]

CLIENT_CONFIG = {
    "web": {
        "client_id": GOOGLE_CLIENT_ID,
        "client_secret": GOOGLE_CLIENT_SECRET,
        "redirect_uris": [GOOGLE_REDIRECT_URI],
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
    }
}


def _build_flow() -> Flow:
    return Flow.from_client_config(
        CLIENT_CONFIG,
        scopes=SCOPES,
        redirect_uri=GOOGLE_REDIRECT_URI,
    )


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

    class Config:
        from_attributes = True


@router.get("/google/login")
async def google_login(request: Request):
    if not GOOGLE_CLIENT_ID or not GOOGLE_CLIENT_SECRET:
        raise HTTPException(
            status_code=503,
            detail="Google OAuth not configured. Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET.",
        )
    flow = _build_flow()
    auth_url, state = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",
    )
    request.session["oauth_state"] = state
    return {"auth_url": auth_url}


@router.get("/google/callback")
async def google_callback(
    request: Request,
    code: str,
    state: str,
    db: AsyncSession = Depends(get_db),
):
    flow = _build_flow()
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

    result = await db.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()

    if user:
        user.google_oauth_token = credentials.token
        user.google_refresh_token = credentials.refresh_token or user.google_refresh_token
        user.full_name = userinfo.get("name", user.full_name)
        user.updated_at = datetime.now(tz=timezone.utc)
    else:
        user = User(
            email=email,
            full_name=userinfo.get("name"),
            role=UserRole.rider,
            google_oauth_token=credentials.token,
            google_refresh_token=credentials.refresh_token,
        )
        db.add(user)

    await db.commit()
    await db.refresh(user)

    request.session["user_id"] = str(user.id)
    return {
        "message": "Login successful",
        "user_id": str(user.id),
        "email": user.email,
        "full_name": user.full_name,
        "needs_phone": not bool(user.phone_number),
    }


@router.post("/phone", response_model=UserResponse)
async def update_phone(
    request: Request,
    body: PhoneUpdateRequest,
    db: AsyncSession = Depends(get_db),
):
    user_id = request.session.get("user_id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated.")

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    existing = await db.execute(
        select(User).where(User.phone_number == body.phone_number, User.id != user.id)
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Phone number already registered.")

    user.phone_number = body.phone_number
    if body.home_address:
        user.home_address = body.home_address
    if body.work_address:
        user.work_address = body.work_address
    if body.subway_line_preference:
        user.subway_line_preference = body.subway_line_preference
    user.updated_at = datetime.now(tz=timezone.utc)

    await db.commit()
    await db.refresh(user)

    return UserResponse(
        id=str(user.id),
        email=user.email,
        full_name=user.full_name,
        phone_number=user.phone_number,
        role=user.role.value,
        home_address=user.home_address,
        work_address=user.work_address,
        subway_line_preference=user.subway_line_preference,
        created_at=user.created_at.isoformat(),
    )


@router.get("/me", response_model=UserResponse)
async def get_me(request: Request, db: AsyncSession = Depends(get_db)):
    user_id = request.session.get("user_id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated.")

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    return UserResponse(
        id=str(user.id),
        email=user.email,
        full_name=user.full_name,
        phone_number=user.phone_number,
        role=user.role.value,
        home_address=user.home_address,
        work_address=user.work_address,
        subway_line_preference=user.subway_line_preference,
        created_at=user.created_at.isoformat(),
    )


@router.post("/logout")
async def logout(request: Request):
    request.session.clear()
    return {"message": "Logged out."}
