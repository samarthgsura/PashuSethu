"""Proves that a sync request really comes from a registered phone, is fresh, and was not changed or copied.

The phone signs each request with its private key (Ed25519). The signed text is these 6 lines:
    device id, METHOD, path?query, unix time, nonce, SHA-256 of the body
and it goes in the headers X-Device-Id, X-Timestamp, X-Nonce and X-Signature (base64).
"""
import base64
import hashlib
import re
import time
import uuid
import zlib
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import Depends, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from .database import get_db
from .security import User, allow_roles, limit

CLOCK_SECONDS = 5 * 60   # how far off the phone's clock may be
MAX_BODY = 1_000_000     # 1 MB, also after unzipping

phone_user = allow_roles("farmer", "paravet")


@dataclass(frozen=True)
class SignedRequest:
    user: User
    device_id: uuid.UUID
    body: bytes


def signed_text(device_id: str, method: str, target: str, timestamp: str, nonce: str, body: bytes) -> bytes:
    return "\n".join((device_id, method, target, timestamp, nonce, hashlib.sha256(body).hexdigest())).encode()


async def raw_body(request: Request) -> bytes:
    return await request.body()


def unzip(body: bytes) -> bytes:
    """Stops at 1 MB, so a tiny file that unzips to gigabytes can't fill the memory."""
    tool = zlib.decompressobj(wbits=31)
    try:
        data = tool.decompress(body, MAX_BODY + 1)
    except zlib.error:
        raise HTTPException(400, "The body is not valid gzip.")
    if len(data) > MAX_BODY:
        raise HTTPException(413, "Request is too large.")
    if not tool.eof or tool.unused_data:
        raise HTTPException(400, "The body is not valid gzip.")
    return data


def signed_request(request: Request, body: bytes = Depends(raw_body), user: User = Depends(phone_user),
                   db: Session = Depends(get_db)) -> SignedRequest:
    limit(db, f"sync:{user.role}:{user.id}", 60, 60)
    refused = HTTPException(401, "This phone is not registered, or the request was changed.")
    head = request.headers
    timestamp, nonce = head.get("x-timestamp", ""), head.get("x-nonce", "")
    try:
        device_id = uuid.UUID(head.get("x-device-id", ""))
        signature = base64.b64decode(head.get("x-signature", ""), validate=True)
    except ValueError:
        raise refused
    if not re.fullmatch(r"[0-9]{10}", timestamp) or not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", nonce):
        raise refused
    key = db.execute(text("SELECT public_key FROM sync.devices WHERE device_id = :d AND role = :r AND user_id = :u"),
                     {"d": device_id, "r": user.role, "u": user.id}).scalar()
    if key is None:
        raise refused
    target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    try:
        Ed25519PublicKey.from_public_bytes(bytes(key)).verify(
            signature, signed_text(head["x-device-id"], request.method, target, timestamp, nonce, body))
    except InvalidSignature:
        raise refused
    now = int(time.time())
    if abs(now - int(timestamp)) > CLOCK_SECONDS:  # the phone corrects itself with this time and tries again
        raise HTTPException(401, "The phone's clock is wrong.", headers={"X-Server-Time": str(now)})
    db.execute(text("DELETE FROM sync.nonces WHERE expires_at < clock_timestamp()"))
    fresh = db.execute(text("INSERT INTO sync.nonces VALUES (:d, :n, clock_timestamp() + make_interval(secs => :s)) "
                            "ON CONFLICT DO NOTHING RETURNING 1"),
                       {"d": device_id, "n": nonce, "s": 2 * CLOCK_SECONDS + 60}).scalar()
    db.commit()
    if not fresh:
        raise HTTPException(409, "This request was already sent. Make a new one.")
    if head.get("content-encoding", "").lower() == "gzip":
        body = unzip(body)
    return SignedRequest(user, device_id, body)
