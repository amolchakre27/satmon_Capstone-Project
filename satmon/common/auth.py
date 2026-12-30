"""JWT bearer tokens with role-based access control."""
import hmac
import time

import jwt

from . import config

ROLES = {  # role -> permissions
    "viewer": {"read"},
    "operator": {"read", "ack"},
    "ingestor": {"ingest"},
    "admin": {"read", "ack", "ingest"},
}
TTL_S = 3600


def _key() -> str:
    key = config.secret("JWT_SECRET")
    if len(key) < 32:
        raise RuntimeError("JWT_SECRET must be at least 32 characters")
    return key


def authenticate(client_id: str, client_secret: str) -> str | None:
    """Return the role. Clients are defined as CLIENTS="id:secret:role,..."."""
    found = None
    for entry in filter(None, config.secret("CLIENTS").split(",")):
        cid, sec, role = entry.split(":")
        same_id = hmac.compare_digest(cid.encode(), client_id.encode())
        same_secret = hmac.compare_digest(sec.encode(), client_secret.encode())
        if same_id and same_secret and role in ROLES:
            found = role
    return found


def issue(subject: str, role: str) -> str:
    now = int(time.time())
    return jwt.encode({"sub": subject, "role": role, "iat": now, "exp": now + TTL_S,
                       "aud": "satmon"}, _key(), algorithm="HS256")


def decode(token: str) -> dict:
    return jwt.decode(token, _key(), algorithms=["HS256"], audience="satmon",
                      options={"require": ["exp", "sub", "aud"]})
