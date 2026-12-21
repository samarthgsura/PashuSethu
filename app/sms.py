"""Sends one SMS through TextBee. In development, SMS_MODE=console prints it in the server window instead."""
import json
import logging
import os
import sys
import urllib.request

log = logging.getLogger("uvicorn.error")
URL = "https://api.textbee.dev/api/v1/gateway/send-sms"


def is_dev() -> bool:
    return os.environ.get("APP_ENV") == "development"


def use_console() -> bool:
    # Never in production: anyone who can read the logs could log in as anyone.
    return is_dev() and os.environ.get("SMS_MODE") == "console"


def ready() -> bool:
    return use_console() or bool(os.environ.get("TEXTBEE_API_KEY"))


def post_to_textbee(api_key: str, phone: str, message: str) -> None:
    """Hand one SMS to TextBee. Raises OSError if TextBee refuses it or can't be reached."""
    request = urllib.request.Request(
        URL, method="POST",
        data=json.dumps({"recipients": [f"+91{phone}"], "message": message}).encode(),
        headers={"x-api-key": api_key, "Content-Type": "application/json", "User-Agent": "sms-client/1.0"})
    urllib.request.urlopen(request, timeout=15).close()


def send_sms(phone: str, message: str) -> bool:
    """True once the SMS is handed over. It can still fail on its way to the phone."""
    if use_console():
        # Some Windows consoles can't print Kannada. That must not stop the login or the reminder.
        code = sys.stdout.encoding or "utf-8"
        print(f"\n[SMS to {phone}] {message}\n".encode(code, "backslashreplace").decode(code), flush=True)
        return True
    try:
        post_to_textbee(os.environ["TEXTBEE_API_KEY"], phone, message)
        return True
    except OSError as e:
        reason = getattr(e, "code", e.__class__.__name__)
        log.error("SMS could not be sent (%s)", reason)  # no phone or OTP in the logs
        return False
