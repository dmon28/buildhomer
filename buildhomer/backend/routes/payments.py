import json
from fastapi import APIRouter, Depends, HTTPException, Request, Header
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from ..db import get_db
from ..models import Trip, Payment, PaymentStatus, TripStatus
from ..utils.dodo_handler import verify_dodo_signature, parse_dodo_event, refund_payment

router = APIRouter(prefix="/payments", tags=["payments"])


@router.post("/webhook/dodo")
async def dodo_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db),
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

    trip_result = await db.execute(select(Trip).where(Trip.id == trip_id))
    trip = trip_result.scalar_one_or_none()
    if not trip:
        return {"status": "ignored", "reason": f"trip {trip_id} not found"}

    new_status_val = event.get("status", "")
    new_payment_status = None
    for member in PaymentStatus:
        if member.value == new_status_val:
            new_payment_status = member
            break

    if new_payment_status:
        trip.payment_status = new_payment_status
        if new_payment_status == PaymentStatus.paid and trip.status == TripStatus.pending:
            trip.status = TripStatus.booked
        if new_payment_status == PaymentStatus.failed:
            trip.status = TripStatus.cancelled

    payment_result = await db.execute(select(Payment).where(Payment.trip_id == trip.id))
    payment = payment_result.scalar_one_or_none()

    if payment:
        if event.get("provider_payment_id"):
            payment.provider_payment_id = event["provider_payment_id"]
        if event.get("provider_event_id"):
            payment.provider_event_id = event["provider_event_id"]
        if new_payment_status:
            payment.status = new_payment_status
        payment.webhook_payload = json.dumps(payload)
    else:
        payment = Payment(
            trip_id=trip.id,
            rider_id=trip.rider_id,
            provider="dodo",
            provider_payment_id=event.get("provider_payment_id"),
            provider_event_id=event.get("provider_event_id"),
            amount_cents=event.get("amount_cents") or trip.fare_cents,
            status=new_payment_status or PaymentStatus.pending,
            webhook_payload=json.dumps(payload),
        )
        db.add(payment)

    await db.commit()

    return {
        "status": "processed",
        "trip_id": str(trip_id),
        "payment_status": trip.payment_status.value,
        "trip_status": trip.status.value,
    }


@router.get("/{trip_id}/status")
async def get_payment_status(
    trip_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    user_id = request.session.get("user_id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated.")

    trip_result = await db.execute(select(Trip).where(Trip.id == trip_id))
    trip = trip_result.scalar_one_or_none()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found.")

    if str(trip.rider_id) != str(user_id):
        raise HTTPException(status_code=403, detail="Access denied.")

    payment_result = await db.execute(select(Payment).where(Payment.trip_id == trip.id))
    payment = payment_result.scalar_one_or_none()

    return {
        "trip_id": trip_id,
        "payment_status": trip.payment_status.value,
        "trip_status": trip.status.value,
        "fare_cents": trip.fare_cents,
        "provider": payment.provider if payment else "dodo",
        "provider_payment_id": payment.provider_payment_id if payment else None,
    }


@router.post("/{trip_id}/refund")
async def request_refund(
    trip_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    user_id = request.session.get("user_id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated.")

    trip_result = await db.execute(select(Trip).where(Trip.id == trip_id))
    trip = trip_result.scalar_one_or_none()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found.")

    if str(trip.rider_id) != str(user_id):
        raise HTTPException(status_code=403, detail="Access denied.")

    if trip.payment_status != PaymentStatus.paid:
        raise HTTPException(status_code=409, detail="Trip is not in a paid state.")

    if trip.status == TripStatus.completed:
        raise HTTPException(status_code=409, detail="Cannot refund a completed trip.")

    payment_result = await db.execute(select(Payment).where(Payment.trip_id == trip.id))
    payment = payment_result.scalar_one_or_none()

    if not payment or not payment.provider_payment_id:
        raise HTTPException(status_code=422, detail="No payment record found.")

    try:
        refund_result = await refund_payment(payment.provider_payment_id)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Refund failed: {e}")

    trip.payment_status = PaymentStatus.refunded
    trip.status = TripStatus.cancelled
    payment.status = PaymentStatus.refunded
    await db.commit()

    return {
        "trip_id": trip_id,
        "refund_status": "refunded",
        "refund_ref": refund_result.get("id"),
    }
