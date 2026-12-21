"""Sharing an animal by QR code, phone to phone, with no internet.

The farmer's app shows a QR code with the animal's record, signed with that phone's own key. A paravet who scans it has the
record at once and can start work. When the paravet's phone syncs, it sends the same code here. We check that it really
came from the owner's phone and is fresh, and then the animal is in the paravet's care.

    PASHU1.<body, base64url>.<Ed25519 signature of everything before it, base64url>
    body: {"d": device id, "a": animal id, "t": unix time, "w": who made it, "r": the record, only for showing}
"""
import base64
import json
import time
import uuid
from typing import Annotated

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from . import security as sec
from .records import Refused, only

GOOD_FOR = 7 * 24 * 60 * 60   # the paravet may be without internet for some days
CLOCK_AHEAD = 24 * 60 * 60    # the farmer's phone may be offline with a wrong clock
BAD = ("bad_code", "This QR code is not from the owner's phone. Ask the farmer to show it again in the app.")


class AnimalShare(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: Annotated[str, Field(max_length=3000, pattern=r"^PASHU1\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]{86}$",
                               description="The text in the farmer's QR code")]


def unpack(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def share_animal(db: Session, user: sec.User, op):
    """Scanning the same code twice changes nothing."""
    only(user, "paravet")
    signed, _, signature = op.code.rpartition(".")
    try:
        body = json.loads(unpack(signed.split(".")[1]))
        device, cow, made = uuid.UUID(body["d"]), body["a"], body["t"]
        if type(cow) is not int or type(made) is not int or not 1 <= cow <= 2_147_483_647:
            raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise Refused(*BAD)
    phone = db.execute(text("SELECT user_id, public_key FROM sync.devices WHERE device_id = :d AND role = 'farmer'"),
                       {"d": device}).first()
    if phone is None:
        raise Refused(*BAD)
    try:
        Ed25519PublicKey.from_public_bytes(bytes(phone.public_key)).verify(unpack(signature), signed.encode())
    except InvalidSignature:
        raise Refused(*BAD)
    if not -CLOCK_AHEAD <= time.time() - made <= GOOD_FOR:
        raise Refused("old_code", "This QR code is too old. Ask the farmer to show a new one.")
    answer = db.execute(text("SELECT auth.take_into_care(:a, :f)"), {"a": cow, "f": phone.user_id}).scalar_one()
    if answer == "not_found":
        raise Refused("not_found", "Animal not found.")
    if answer == "not_active":
        raise Refused("not_active", "This animal is sold or dead.")
    return "animals", cow
