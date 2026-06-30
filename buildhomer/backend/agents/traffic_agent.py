import os
import httpx
from typing import Optional
from backend.utils.mta_client import get_line_status
from backend.llm_client import llm_structured

GOOGLE_MAPS_API_KEY = os.getenv("GOOGLE_MAPS_API_KEY", "")
MAPS_DIRECTIONS_URL = "https://maps.googleapis.com/maps/api/directions/json"
MAPS_DISTANCE_URL = "https://maps.googleapis.com/maps/api/distancematrix/json"

VAN_FARE_CENTS = 600
UBER_ESTIMATE_CENTS = 2500


async def get_drive_duration(
    origin: str,
    destination: str,
    departure_time: str = "now",
) -> Optional[dict]:
    if not GOOGLE_MAPS_API_KEY:
        return {"duration_seconds": 1800, "duration_text": "~30 min", "source": "stub"}
    params = {
        "origin": origin,
        "destination": destination,
        "mode": "driving",
        "departure_time": departure_time,
        "traffic_model": "best_guess",
        "key": GOOGLE_MAPS_API_KEY,
    }
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(MAPS_DIRECTIONS_URL, params=params)
            resp.raise_for_status()
            data = resp.json()
        if data.get("status") != "OK":
            return None
        leg = data["routes"][0]["legs"][0]
        return {
            "duration_seconds": leg["duration_in_traffic"]["value"],
            "duration_text": leg["duration_in_traffic"]["text"],
            "distance_text": leg["distance"]["text"],
            "source": "google_maps",
        }
    except Exception as e:
        print(f"Google Maps error: {e}")
        return None


async def get_transit_duration(
    origin: str,
    destination: str,
    departure_time: str = "now",
) -> Optional[dict]:
    if not GOOGLE_MAPS_API_KEY:
        return {"duration_seconds": 2700, "duration_text": "~45 min", "source": "stub"}
    params = {
        "origin": origin,
        "destination": destination,
        "mode": "transit",
        "transit_mode": "subway",
        "departure_time": departure_time,
        "key": GOOGLE_MAPS_API_KEY,
    }
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(MAPS_DIRECTIONS_URL, params=params)
            resp.raise_for_status()
            data = resp.json()
        if data.get("status") != "OK":
            return None
        leg = data["routes"][0]["legs"][0]
        return {
            "duration_seconds": leg["duration"]["value"],
            "duration_text": leg["duration"]["text"],
            "distance_text": leg["distance"]["text"],
            "source": "google_transit",
        }
    except Exception as e:
        print(f"Google Transit error: {e}")
        return None


async def analyze_commute(
    origin_address: str,
    destination_address: str,
    subway_lines: list[str],
    urgency_score: float = 0.5,
    departure_time: str = "now",
) -> dict:
    mta_status, drive_info, transit_info = (
        await get_line_status(subway_lines)
        if subway_lines else {"has_disruption": False, "disruptions": []},
        await get_drive_duration(origin_address, destination_address, departure_time),
        await get_transit_duration(origin_address, destination_address, departure_time),
    )

    import asyncio
    mta_status, drive_info, transit_info = await asyncio.gather(
        get_line_status(subway_lines) if subway_lines else _noop_mta(),
        get_drive_duration(origin_address, destination_address, departure_time),
        get_transit_duration(origin_address, destination_address, departure_time),
    )

    drive_minutes = (drive_info["duration_seconds"] // 60) if drive_info else 35
    transit_minutes = (transit_info["duration_seconds"] // 60) if transit_info else 45
    has_disruption = mta_status.get("has_disruption", False) if mta_status else False

    schema = {
        "recommendation": "van | subway | uber",
        "confidence": "float 0.0-1.0",
        "reason": "string, 1-2 sentences",
        "van_eta_minutes": "integer",
        "time_saved_vs_subway_minutes": "integer",
    }

    prompt = (
        f"Origin: {origin_address}\n"
        f"Destination: {destination_address}\n"
        f"Subway lines: {', '.join(subway_lines)}\n"
        f"MTA disruption: {'YES' if has_disruption else 'NO'}\n"
        f"Drive time: {drive_minutes} min\n"
        f"Transit time: {transit_minutes} min\n"
        f"Urgency score: {urgency_score:.2f} (1.0 = critical meeting)\n"
        f"Van fare: $6.00 flat\n\n"
        "Should this NYC commuter take the Buildhomer van, subway, or Uber?"
    )

    try:
        ai_rec = await llm_structured(
            system_prompt=(
                "You are a NYC commute optimizer. Given MTA status, drive times, and meeting urgency, "
                "recommend the best commute mode. Prefer van when MTA is disrupted or urgency >= 0.6."
            ),
            user_prompt=prompt,
            output_schema=schema,
        )
    except Exception as e:
        print(f"Traffic AI analysis failed: {e}")
        ai_rec = {
            "recommendation": "van" if has_disruption or urgency_score >= 0.6 else "subway",
            "confidence": 0.7,
            "reason": "MTA disruption detected." if has_disruption else "Subway appears on time.",
            "van_eta_minutes": drive_minutes + 5,
            "time_saved_vs_subway_minutes": max(0, transit_minutes - drive_minutes - 5),
        }

    return {
        "origin": origin_address,
        "destination": destination_address,
        "subway_lines": subway_lines,
        "mta_status": mta_status,
        "drive_duration": drive_info,
        "transit_duration": transit_info,
        "urgency_score": urgency_score,
        "recommendation": ai_rec,
    }


async def _noop_mta():
    return {"has_disruption": False, "disruptions": [], "lines_checked": []}
