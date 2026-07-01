import os
import asyncio
import httpx
from typing import Optional
from dotenv import load_dotenv
from google.transit import gtfs_realtime_pb2

load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), "..", "..", ".env"))

MTA_API_KEY = os.getenv("MTA_API_KEY", "")

MTA_FEEDS = {
    "ace":     "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-ace",
    "bdfm":    "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-bdfm",
    "g":       "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-g",
    "jz":      "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-jz",
    "l":       "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-l",
    "nqrw":    os.getenv(
                   "MTA_NQRW_FEED",
                   "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-nqrw",
               ),
    "1234567": "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs",
    "sir":     "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-si",
}

LINE_TO_FEED = {
    "A": "ace", "C": "ace", "E": "ace",
    "B": "bdfm", "D": "bdfm", "F": "bdfm", "M": "bdfm",
    "G": "g",
    "J": "jz", "Z": "jz",
    "L": "l",
    "N": "nqrw", "Q": "nqrw", "R": "nqrw", "W": "nqrw",
    "1": "1234567", "2": "1234567", "3": "1234567",
    "4": "1234567", "5": "1234567", "6": "1234567", "7": "1234567",
    "SIR": "sir",
}


def _build_headers() -> dict:
    """MTA GTFS-RT feeds are publicly accessible without an API key since 2023.
    Still send the key if one is configured."""
    if MTA_API_KEY:
        return {"x-api-key": MTA_API_KEY}
    return {}


async def fetch_feed(feed_key: str) -> Optional[gtfs_realtime_pb2.FeedMessage]:
    url = MTA_FEEDS.get(feed_key)
    if not url:
        return None
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(url, headers=_build_headers())
            resp.raise_for_status()
            feed = gtfs_realtime_pb2.FeedMessage()
            feed.ParseFromString(resp.content)
            return feed
    except Exception as e:
        print(f"[mta] feed fetch error [{feed_key}]: {e}")
        return None


def _parse_disruptions(
    feed: gtfs_realtime_pb2.FeedMessage,
    lines: list[str],
) -> list[dict]:
    disruptions = []
    line_set = {l.upper() for l in lines}

    for entity in feed.entity:
        if entity.HasField("alert"):
            alert = entity.alert
            affected = {
                ie.route_id.upper()
                for ie in alert.informed_entity
                if ie.route_id
            }
            matched = affected & line_set
            if matched:
                header = (
                    alert.header_text.translation[0].text
                    if alert.header_text.translation else ""
                )
                desc = (
                    alert.description_text.translation[0].text
                    if alert.description_text.translation else ""
                )
                disruptions.append({
                    "lines": list(matched),
                    "header": header,
                    "description": desc,
                    "cause": alert.cause,
                    "effect": alert.effect,
                    "delay_seconds": 0,
                })

        elif entity.HasField("trip_update"):
            tu = entity.trip_update
            route_id = tu.trip.route_id.upper()
            if route_id not in line_set:
                continue
            for stu in tu.stop_time_update:
                delay = 0
                if stu.HasField("arrival") and stu.arrival.delay:
                    delay = stu.arrival.delay
                elif stu.HasField("departure") and stu.departure.delay:
                    delay = stu.departure.delay
                if delay > 300:
                    disruptions.append({
                        "lines": [route_id],
                        "header": (
                            f"{route_id} train delayed ~{delay // 60} min"
                            f" (stop {stu.stop_id})"
                        ),
                        "description": "",
                        "cause": 0,
                        "effect": 1,
                        "delay_seconds": delay,
                    })

    return disruptions


async def get_line_status(lines: list[str]) -> dict:
    feed_keys = {
        LINE_TO_FEED[l.upper()]
        for l in lines
        if l.upper() in LINE_TO_FEED
    }

    if not feed_keys:
        return {
            "lines_checked": lines,
            "disruptions": [],
            "has_disruption": False,
            "disruption_count": 0,
        }

    feeds = await asyncio.gather(*[fetch_feed(fk) for fk in feed_keys])

    all_disruptions: list[dict] = []
    for feed in feeds:
        if feed:
            all_disruptions.extend(_parse_disruptions(feed, lines))

    seen: dict[str, dict] = {}
    for d in all_disruptions:
        key = d["header"]
        if key and (key not in seen or seen[key]["delay_seconds"] < d["delay_seconds"]):
            seen[key] = d

    unique = list(seen.values())

    return {
        "lines_checked": lines,
        "disruptions": unique,
        "has_disruption": len(unique) > 0,
        "disruption_count": len(unique),
    }


async def get_next_departures(
    stop_id: str,
    line: str,
    direction: str = "N",
    limit: int = 3,
) -> list[dict]:
    feed_key = LINE_TO_FEED.get(line.upper())
    if not feed_key:
        return []
    feed = await fetch_feed(feed_key)
    if not feed:
        return []

    departures = []
    for entity in feed.entity:
        if not entity.HasField("trip_update"):
            continue
        tu = entity.trip_update
        if tu.trip.route_id.upper() != line.upper():
            continue
        for stu in tu.stop_time_update:
            if stu.stop_id.startswith(stop_id):
                ts = None
                if stu.HasField("departure") and stu.departure.time:
                    ts = stu.departure.time
                elif stu.HasField("arrival") and stu.arrival.time:
                    ts = stu.arrival.time
                if ts:
                    departures.append({
                        "trip_id": tu.trip.trip_id,
                        "route_id": tu.trip.route_id,
                        "stop_id": stu.stop_id,
                        "departure_unix": ts,
                    })

    departures.sort(key=lambda x: x["departure_unix"])
    return departures[:limit]
