from fastapi import APIRouter, Query
from ..utils.mta_client import get_line_status

router = APIRouter(prefix="/traffic", tags=["traffic"])


@router.get("/mta-status")
async def mta_status(
    lines: str = Query(..., description="Comma-separated subway lines, e.g. N,W,4,5"),
):
    line_list = [l.strip().upper() for l in lines.split(",") if l.strip()]
    if not line_list:
        return {}

    status = await get_line_status(line_list)

    per_line: dict[str, dict] = {}
    disruption_map: dict[str, int] = {}

    for d in status.get("disruptions", []):
        delay_sec = d.get("delay_seconds", 0)
        delay_min = delay_sec // 60 if delay_sec else 5
        for ln in d.get("lines", []):
            if ln not in disruption_map or disruption_map[ln] < delay_min:
                disruption_map[ln] = delay_min

    for ln in line_list:
        if ln in disruption_map:
            per_line[ln] = {
                "status": "delayed",
                "delay_minutes": disruption_map[ln],
                "summary": f"{ln} train delayed ~{disruption_map[ln]} min",
            }
        else:
            per_line[ln] = {
                "status": "good_service",
                "delay_minutes": 0,
                "summary": f"{ln} train — good service",
            }

    return {
        "lines": per_line,
        "has_disruption": status.get("has_disruption", False),
        "checked_at": __import__("datetime").datetime.utcnow().isoformat() + "Z",
    }
