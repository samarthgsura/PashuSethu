"""The link to the database for the app's own limited account (pashusetu_app), never the owner's."""
import hashlib
import hmac
import os
from urllib.parse import urlsplit, urlunsplit


def hosted() -> bool:
    """Render sets RENDER on every server it runs."""
    return bool(os.environ.get("RENDER"))


def app_database_url() -> str | None:
    """APP_DATABASE_URL if it is set. On Render its password is made from AUTH_SECRET, so nobody has to copy one."""
    given, owner, secret = (os.environ.get(k) for k in ("APP_DATABASE_URL", "DATABASE_URL", "AUTH_SECRET"))
    if given or not (hosted() and owner and len(secret or "") >= 32):
        return given or None
    password = hmac.new(secret.encode(), b"database account pashusetu_app", hashlib.sha256).hexdigest()
    link = urlsplit(owner)
    return urlunsplit(link._replace(netloc=f"pashusetu_app:{password}@{link.netloc.rpartition('@')[2]}"))
