import json
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Request, Header
from supabase import Client
from ..db import get_supabase
from ..utils.dodo_handler import verify_dodo_signature, parse_dodo_event, refund_payment

router = APIRouter(prefix="/payments", tags=["payments"])


@router.post("/webhook/dodo")
async def dodo_webhook(
    request: Request,
    sb: Client = Depends(get_supabase),
    x_dodo_signature: str = Header(default=""),
):
    payload_bytes = await request.body()

    if not verify_dodo_signature(payload_bytes, x_dodo_signature):
        raise HTTPException(status_code=401, detail="Invalid webhook signature.")

    try:
        payload = json.loads(payload_bytes)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON payload.")

    event = parse_dodo_event(payload)
    trip_id = event.get("trip_id")

    if not trip_id:
        return {"status": "ignored", "reason": "no trip_id in metadata"}

    trip_resp = sb.table("trips").select("*").eq("id", trip_id).limit(1).execute()
    trip = trip_resp.data[0] if trip_resp.data else None
    if not trip:
        return {"status": "ignored", "reason": f"trip {trip_id} not found"}

    new_status = event.get("status", "")
    now_iso = datetime.now(tz=timezone.utc).isoformat()

    trip_update: dict = {"updated_at": now_iso}
    if new_status:
        trip_update["payment_status"] = new_status
        if new_status == "paid" and trip["status"] == "pending":
            trip_update["status"] = "booked"
        if new_status == "failed":
            trip_update["status"] = "cancelled"

    sb.table("trips").update(trip_update).eq("id", trip_id).execute()

    pay_resp = sb.table("payments").select("*").eq("trip_id", trip_id).limit(1).execute()
    payment = pay_resp.data[0] if pay_resp.data else None

    if payment:
        pay_update: dict = {"updated_at": now_iso, "webhook_payload": json.dumps(payload)}
        if event.get("provider_payment_id"):
            pay_update["provider_payment_id"] = event["provider_payment_id"]
        if event.get("provider_event_id"):
            pay_update["provider_event_id"] = event["provider_event_id"]
        if new_status:
            pay_update["status"] = new_status
        sb.table("payments").update(pay_update).eq("id", payment["id"]).execute()
    else:
        sb.table("payments").insert({
            "trip_id": trip_id,
            "rider_id": trip["rider_id"],
            "provider": "dodo",
            "provider_payment_id": event.get("provider_payment_id"),
            "provider_event_id": event.get("provider_event_id"),
            "amount_cents": event.get("amount_cents") or trip["fare_cents"],
            "status": new_status or "pending",
            "webhook_payload": json.dumps(payload),
        }).execute()

    return {
        "status": "processed",
        "trip_id": trip_id,
        "payment_status": trip_update.get("payment_status", trip["payment_status"]),
        "trip_status": trip_update.get("status", trip["status"]),
    }


@router.get("/{trip_id}/status")
async def get_payment_status(
    trip_id: str,
    request: Request,
    sb: Client = Depends(get_supabase),
):
    user_id = request.session.get("user_id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated.")

    trip_resp = sb.table("trips").select("*").eq("id", trip_id).limit(1).execute()
    trip = trip_resp.data[0] if trip_resp.data else None
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found.")

    if str(trip["rider_id"]) != str(user_id):
        raise HTTPException(status_code=403, detail="Access denied.")

    pay_resp = sb.table("payments").select("*").eq("trip_id", trip_id).limit(1).execute()
    payment = pay_resp.data[0] if pay_resp.data else None

    return {
        "trip_id": trip_id,
        "payment_status": trip["payment_status"],
        "trip_status": trip["status"],
        "fare_cents": trip["fare_cents"],
        "provider": payment["provider"] if payment else "dodo",
        "provider_payment_id": payment.get("provider_payment_id") if payment else None,
    }


@router.post("/{trip_id}/refund")
async def request_refund(
    trip_id: str,
    request: Request,
    sb: Client = Depends(get_supabase),
):
    user_id = request.session.get("user_id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated.")

    trip_resp = sb.table("trips").select("*").eq("id", trip_id).limit(1).execute()
    trip = trip_resp.data[0] if trip_resp.data else None
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found.")

    if str(trip["rider_id"]) != str(user_id):
        raise HTTPException(status_code=403, detail="Access denied.")

    if trip["payment_status"] != "paid":
        raise HTTPException(status_code=409, detail="Trip is not in a paid state.")

    if trip["status"] == "completed":
        raise HTTPException(status_code=409, detail="Cannot refund a completed trip.")

    pay_resp = sb.table("payments").select("*").eq("trip_id", trip_id).limit(1).execute()
    payment = pay_resp.data[0] if pay_resp.data else None

    if not payment or not payment.get("provider_payment_id"):
        raise HTTPException(status_code=422, detail="No payment record found.")

    try:
        refund_result = await refund_payment(payment["provider_payment_id"])
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Refund failed: {e}")

    now_iso = datetime.now(tz=timezone.utc).isoformat()
    sb.table("trips").update({
        "payment_status": "refunded",
        "status": "cancelled",
        "updated_at": now_iso,
    }).eq("id", trip_id).execute()
    sb.table("payments").update({
        "status": "refunded",
        "updated_at": now_iso,
    }).eq("id", payment["id"]).execute()

    return {
        "trip_id": trip_id,
        "refund_status": "refunded",
        "refund_ref": refund_result.get("id"),
    }
