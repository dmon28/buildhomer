import os
import hmac
import hashlib
import json
from typing import Optional
from dotenv import load_dotenv

load_dotenv()

DODO_API_KEY = os.getenv("DODO_API_KEY", "")
DODO_API_SECRET = os.getenv("DODO_API_SECRET", "")
DODO_BASE_URL = "https://api.dodopayments.com/v1"

FARE_CENTS = 600


def verify_dodo_signature(payload_bytes: bytes, signature_header: str) -> bool:
    if not DODO_API_SECRET:
        return True
    expected = hmac.new(
        DODO_API_SECRET.encode(),
        payload_bytes,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature_header or "")


def parse_dodo_event(payload: dict) -> dict:
    event_type = payload.get("type", "")
    data = payload.get("data", {})

    result = {
        "event_type": event_type,
        "provider_payment_id": data.get("id") or payload.get("id"),
        "provider_event_id": payload.get("id"),
        "amount_cents": data.get("amount"),
        "currency": data.get("currency", "USD").upper(),
        "status": _map_status(event_type),
        "metadata": data.get("metadata", {}),
        "rider_email": data.get("customer", {}).get("email"),
        "raw": payload,
    }

    trip_id = result["metadata"].get("trip_id") or data.get("trip_id")
    result["trip_id"] = trip_id
    return result


def _map_status(event_type: str) -> str:
    mapping = {
        "payment.succeeded": "paid",
        "payment.failed": "failed",
        "payment.refunded": "refunded",
        "charge.succeeded": "paid",
        "charge.failed": "failed",
        "refund.created": "refunded",
    }
    return mapping.get(event_type, "pending")


async def create_payment_intent(
    trip_id: str,
    rider_email: str,
    amount_cents: int = FARE_CENTS,
    currency: str = "USD",
    description: str = "Buildhomer van trip",
) -> dict:
    import httpx
    headers = {
        "Authorization": f"Bearer {DODO_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "amount": amount_cents,
        "currency": currency.lower(),
        "description": description,
        "metadata": {"trip_id": trip_id},
        "customer": {"email": rider_email},
        "capture_method": "automatic",
    }
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.post(
            f"{DODO_BASE_URL}/payment_intents",
            headers=headers,
            json=payload,
        )
        resp.raise_for_status()
        return resp.json()


async def refund_payment(provider_payment_id: str, amount_cents: Optional[int] = None) -> dict:
    import httpx
    headers = {
        "Authorization": f"Bearer {DODO_API_KEY}",
        "Content-Type": "application/json",
    }
    payload: dict = {"payment_id": provider_payment_id}
    if amount_cents:
        payload["amount"] = amount_cents
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.post(
            f"{DODO_BASE_URL}/refunds",
            headers=headers,
            json=payload,
        )
        resp.raise_for_status()
        return resp.json()
