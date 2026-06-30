"""
predict-route endpoint — added to the trips router via include in main.
Kept in its own file to stay focused.
"""
from datetime import datetime, timezone, timedelta
from typing import Optional
from fastapi import APIRouter, Query
from ..agents.traffic_agent import get_drive_duration, get_transit_duration
from ..utils.mta_client import get_line_status

router = APIRouter(tags=["trips"])

NYC_SUBWAY_LINES = ['N', 'W', 'Q', 'R', '4', '5', '6', '7', 'L', 'A', 'C', 'E']
DEFAULT_FARE = 6.00
DEFAULT_CAPACITY = 14


def _parse_arrival_time(desired_arrival_time: str) -> datetime:
    now = datetime.now(tz=timezone.utc)
    try:
        h, m = [int(x) for x in desired_arrival_time.split(':')]
        t = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if t < now:
            t += timedelta(days=1)
        return t
    except Exception:
        return now + timedelta(minutes=90)


def _format_time(dt: datetime) -> str:
    local_offset = timedelta(hours=-4)
    local = dt + local_offset
    h, m = local.hour, local.minute
    period = 'AM' if h < 12 else 'PM'
    h = h % 12 or 12
    return f"{h:02d}:{m:02d} {period}"


@router.get('/trips/predict-route')
async def predict_route(
    origin_address: str = Query(...),
    destination_address: str = Query(...),
    desired_arrival_time: str = Query('09:00'),
    subway_lines: Optional[str] = Query(None),
):
    arrival_dt = _parse_arrival_time(desired_arrival_time)
    now = datetime.now(tz=timezone.utc)

    drive_info, transit_info = None, None
    try:
        import asyncio
        drive_info, transit_info = await asyncio.gather(
            get_drive_duration(origin_address, destination_address),
            get_transit_duration(origin_address, destination_address),
        )
    except Exception as e:
        print(f"[predict-route] traffic fetch error: {e}")

    van_drive_seconds = drive_info['duration_seconds'] if drive_info else 1800
    van_eta_minutes = max(5, (van_drive_seconds // 60) + 5)

    subway_eta_minutes = None
    if transit_info:
        subway_eta_minutes = transit_info['duration_seconds'] // 60

    lines_to_check = []
    if subway_lines:
        lines_to_check = [l.strip().upper() for l in subway_lines.split(',') if l.strip()]

    mta_delay_minutes = 0
    if lines_to_check:
        try:
            mta = await get_line_status(lines_to_check)
            for d in mta.get('disruptions', []):
                delay_sec = d.get('delay_seconds', 0)
                mta_delay_minutes = max(mta_delay_minutes, delay_sec // 60)
        except Exception as e:
            print(f"[predict-route] MTA check error: {e}")

    if subway_eta_minutes and mta_delay_minutes:
        subway_eta_minutes += mta_delay_minutes

    pickup_dt = arrival_dt - timedelta(minutes=van_eta_minutes)
    if pickup_dt < now:
        pickup_dt = now + timedelta(minutes=5)

    dropoff_dt = pickup_dt + timedelta(minutes=van_eta_minutes)

    return {
        'van_eta_minutes': van_eta_minutes,
        'van_fare': DEFAULT_FARE,
        'seats_available': DEFAULT_CAPACITY,
        'estimated_pickup_time': _format_time(pickup_dt),
        'estimated_dropoff_time': _format_time(dropoff_dt),
        'subway_eta_minutes': subway_eta_minutes,
        'mta_delay_minutes': mta_delay_minutes,
        'drive_info': drive_info,
        'transit_info': transit_info,
        'route_id': None,
    }
