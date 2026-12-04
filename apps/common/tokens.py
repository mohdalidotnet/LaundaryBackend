"""Access tokens (JWT) and refresh tokens (opaque, stored hashed in refresh_tokens)."""
import hashlib
import secrets

import jwt
from django.conf import settings
from django.utils import timezone


def _cfg():
    return settings.JWT


def create_access_token(user) -> tuple[str, int]:
    cfg = _cfg()
    now = timezone.now()
    exp = now + cfg["ACCESS_TTL"]
    payload = {
        "sub": str(user.user_id),
        "username": user.username,
        "role": user.role_code,
        "tenant_id": user.tenant_id,
        "inst_id": user.inst_id,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "iss": cfg["ISSUER"],
        "typ": "access",
    }
    token = jwt.encode(payload, cfg["SIGNING_KEY"], algorithm=cfg["ALGORITHM"])
    return token, int(cfg["ACCESS_TTL"].total_seconds())


def decode_access_token(token: str) -> dict:
    cfg = _cfg()
    payload = jwt.decode(token, cfg["SIGNING_KEY"], algorithms=[cfg["ALGORITHM"]], issuer=cfg["ISSUER"],
                         options={"require": ["exp", "sub", "typ"]})
    if payload.get("typ") != "access":
        raise jwt.InvalidTokenError("Wrong token type")
    return payload


def new_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def hash_token(token: str) -> str:
    # Matches the format already present in refresh_tokens.token_hash (SHA-256, upper-case hex).
    return hashlib.sha256(token.encode("utf-8")).hexdigest().upper()
