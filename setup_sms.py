"""Switch OTPs from the server window to real SMS. Double-click setup_sms.bat, or run this file.

Asks for your TextBee API key (typed hidden), sends a test SMS, and saves the key in .env only if that worked.
"""
import getpass
import re
from pathlib import Path

from app.security import clean_phone
from app.sms import post_to_textbee

ENV = Path(__file__).parent / ".env"


def save_key(env: Path, key: str) -> None:
    lines = [line for line in env.read_text(encoding="utf-8").splitlines()
             if not re.match(r"\s*(TEXTBEE_API_KEY|SMS_MODE)\s*=", line)]
    env.write_text("\n".join(lines + [f"TEXTBEE_API_KEY={key}"]) + "\n", encoding="utf-8")


def main() -> None:
    key = getpass.getpass("Paste your TextBee API key (it stays hidden), then press Enter: ").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{10,200}", key):
        raise SystemExit("That doesn't look like an API key. Copy it again from the TextBee dashboard.")
    try:
        phone = clean_phone(input("Phone number for the test SMS: "))
        post_to_textbee(key, phone, "PashuSetu test: SMS is working.")
    except ValueError as e:
        raise SystemExit(str(e))
    except OSError as e:
        code = getattr(e, "code", None)
        raise SystemExit({401: "TextBee says the key is wrong.",
                          429: "TextBee says you have reached your SMS limit."}.get(
            code, f"TextBee did not accept the SMS ({code or e.__class__.__name__}). Is the Android phone connected?")
            + " Nothing was changed.")
    save_key(ENV, key)
    print("\nTextBee accepted the SMS and the key is saved in .env.")
    print("It should reach the phone within a minute. Now close and restart start_server.bat.")


if __name__ == "__main__":
    main()
