import os
from twilio.rest import Client
from twilio.base.exceptions import TwilioRestException
from dotenv import load_dotenv

load_dotenv()

TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID", "")
TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN", "")
TWILIO_PHONE_NUMBER = os.getenv("TWILIO_PHONE_NUMBER", "")
TWILIO_WHATSAPP_NUMBER = os.getenv("TWILIO_WHATSAPP_NUMBER", f"whatsapp:{TWILIO_PHONE_NUMBER}")

_client: Client | None = None


def get_twilio_client() -> Client:
    global _client
    if _client is None:
        _client = Client(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN)
    return _client


def send_sms(to: str, body: str) -> dict:
    if not TWILIO_ACCOUNT_SID or not TWILIO_AUTH_TOKEN:
        print(f"[SMS STUB] To: {to} | Body: {body}")
        return {"status": "stub", "to": to, "body": body}
    try:
        client = get_twilio_client()
        msg = client.messages.create(
            body=body,
            from_=TWILIO_PHONE_NUMBER,
            to=to,
        )
        return {"sid": msg.sid, "status": msg.status, "to": to}
    except TwilioRestException as e:
        print(f"Twilio SMS error: {e}")
        raise


def send_whatsapp(to: str, body: str) -> dict:
    if not TWILIO_ACCOUNT_SID or not TWILIO_AUTH_TOKEN:
        print(f"[WhatsApp STUB] To: {to} | Body: {body}")
        return {"status": "stub", "to": to, "body": body}
    try:
        client = get_twilio_client()
        wa_to = f"whatsapp:{to}" if not to.startswith("whatsapp:") else to
        msg = client.messages.create(
            body=body,
            from_=TWILIO_WHATSAPP_NUMBER,
            to=wa_to,
        )
        return {"sid": msg.sid, "status": msg.status, "to": wa_to}
    except TwilioRestException as e:
        print(f"Twilio WhatsApp error: {e}")
        raise


def send_trip_confirmation(phone: str, trip_id: str, van_number: str, eta: str, fare: str = "$6.00") -> dict:
    body = (
        f"Buildhomer confirmed! Van #{van_number} picking you up ~{eta}. "
        f"Fare: {fare}. Trip ID: {trip_id[:8]}. "
        "Reply CANCEL to cancel."
    )
    return send_sms(phone, body)


def send_mta_disruption_alert(
    phone: str,
    lines: list[str],
    van_eta: str,
    booking_url: str = "",
) -> dict:
    line_str = "/".join(lines)
    body = (
        f"Alert: {line_str} train disruption detected. "
        f"Van available, ETA {van_eta}. "
        f"Reply '1' to book or visit: {booking_url}"
    )
    return send_sms(phone, body)


def send_failsafe_alert(phone: str, trip_id: str, provider: str = "Uber") -> dict:
    body = (
        f"Your Buildhomer van is running late. "
        f"We've arranged a {provider} backup for trip {trip_id[:8]}. "
        "No extra charge. Details incoming."
    )
    return send_sms(phone, body)


def send_driver_manifest(phone: str, manifest_url: str, pickup_count: int) -> dict:
    body = (
        f"Buildhomer manifest ready: {pickup_count} riders. "
        f"View: {manifest_url}"
    )
    return send_sms(phone, body)


def send_booking_prompt(phone: str, reply_keyword: str = "1") -> dict:
    body = (
        f"N train stalled. Your Buildhomer van is ready. "
        f"Reply '{reply_keyword}' to confirm your $6 seat."
    )
    return send_sms(phone, body)
