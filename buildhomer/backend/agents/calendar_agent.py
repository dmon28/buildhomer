import os
import json
from datetime import datetime, timedelta, timezone
from typing import Optional
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from backend.llm_client import llm_structured

SCOPES = ["https://www.googleapis.com/auth/calendar.readonly"]

URGENCY_KEYWORDS = [
    "standup", "meeting", "interview", "presentation", "demo",
    "review", "sync", "call", "conference", "board", "client",
    "deadline", "pitch", "all-hands", "all hands",
]

COMMUTE_BUFFER_MINUTES = 75


def _build_calendar_service(oauth_token: str, refresh_token: str):
    creds = Credentials(
        token=oauth_token,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.getenv("GOOGLE_CLIENT_ID", ""),
        client_secret=os.getenv("GOOGLE_CLIENT_SECRET", ""),
        scopes=SCOPES,
    )
    return build("calendar", "v3", credentials=creds, cache_discovery=False)


async def get_morning_events(
    oauth_token: str,
    refresh_token: str,
    target_date: Optional[datetime] = None,
    window_start_hour: int = 7,
    window_end_hour: int = 11,
) -> list[dict]:
    if target_date is None:
        target_date = datetime.now(tz=timezone.utc)

    day_start = target_date.replace(hour=window_start_hour, minute=0, second=0, microsecond=0)
    day_end = target_date.replace(hour=window_end_hour, minute=0, second=0, microsecond=0)

    try:
        service = _build_calendar_service(oauth_token, refresh_token)
        events_result = (
            service.events()
            .list(
                calendarId="primary",
                timeMin=day_start.isoformat(),
                timeMax=day_end.isoformat(),
                singleEvents=True,
                orderBy="startTime",
                maxResults=20,
            )
            .execute()
        )
        items = events_result.get("items", [])
        return items
    except HttpError as e:
        print(f"Google Calendar API error: {e}")
        return []
    except Exception as e:
        print(f"Calendar fetch error: {e}")
        return []


def _compute_base_urgency(event: dict) -> float:
    summary = (event.get("summary") or "").lower()
    description = (event.get("description") or "").lower()
    text = summary + " " + description

    urgency = 0.0
    for kw in URGENCY_KEYWORDS:
        if kw in text:
            urgency += 0.15

    attendees = event.get("attendees", [])
    if len(attendees) > 5:
        urgency += 0.2
    elif len(attendees) > 1:
        urgency += 0.1

    start_str = event.get("start", {}).get("dateTime", "")
    if start_str:
        try:
            start_dt = datetime.fromisoformat(start_str)
            start_hour = start_dt.hour
            if 8 <= start_hour <= 9:
                urgency += 0.3
            elif 9 < start_hour <= 10:
                urgency += 0.15
        except Exception:
            pass

    return min(urgency, 1.0)


async def score_urgency_with_ai(event: dict) -> float:
    summary = event.get("summary", "Untitled")
    description = (event.get("description") or "")[:500]
    attendee_count = len(event.get("attendees", []))
    start_str = event.get("start", {}).get("dateTime", "")

    schema = {
        "urgency_score": "float between 0.0 and 1.0",
        "reason": "string explaining the score",
        "recommended_departure_minutes_before": "integer",
    }

    prompt = (
        f"Event: '{summary}'\n"
        f"Description: {description}\n"
        f"Start time: {start_str}\n"
        f"Attendee count: {attendee_count}\n\n"
        "Score urgency for a NYC commuter deciding whether to take a van instead of the subway. "
        "1.0 = extremely urgent (client pitch, interview, board meeting). 0.0 = can skip/rescheduled easily."
    )

    try:
        result = await llm_structured(
            system_prompt="You are a calendar urgency scoring assistant for NYC commuters.",
            user_prompt=prompt,
            output_schema=schema,
        )
        return float(result.get("urgency_score", 0.5))
    except Exception as e:
        print(f"AI urgency scoring failed: {e}, falling back to rule-based")
        return _compute_base_urgency(event)


async def detect_urgent_morning_event(
    oauth_token: str,
    refresh_token: str,
    target_date: Optional[datetime] = None,
) -> dict:
    events = await get_morning_events(oauth_token, refresh_token, target_date)

    if not events:
        return {
            "has_urgent_event": False,
            "urgency_score": 0.0,
            "event": None,
            "recommended_van_departure": None,
        }

    scored_events = []
    for ev in events:
        score = await score_urgency_with_ai(ev)
        scored_events.append((score, ev))

    scored_events.sort(key=lambda x: x[0], reverse=True)
    top_score, top_event = scored_events[0]

    recommended_departure = None
    start_str = top_event.get("start", {}).get("dateTime", "")
    if start_str:
        try:
            start_dt = datetime.fromisoformat(start_str)
            recommended_departure = (
                start_dt - timedelta(minutes=COMMUTE_BUFFER_MINUTES)
            ).isoformat()
        except Exception:
            pass

    return {
        "has_urgent_event": top_score >= 0.4,
        "urgency_score": top_score,
        "event": {
            "id": top_event.get("id"),
            "summary": top_event.get("summary"),
            "start": start_str,
            "location": top_event.get("location"),
            "attendee_count": len(top_event.get("attendees", [])),
        },
        "recommended_van_departure": recommended_departure,
    }
