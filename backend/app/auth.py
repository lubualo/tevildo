"""
Single-user authentication.

Credentials come from env (TEVILDO_USERNAME, TEVILDO_PASSWORD_HASH as an
argon2id hash, SESSION_SECRET). A successful login sets a signed, httpOnly
session cookie; every protected router depends on `require_session`.

The session payload records the authentication methods used (`amr`).
Today that is ["pwd"]; Phase 9 adds a TOTP step that appends "otp", and
REQUIRED_FACTORS grows to {"pwd", "otp"} without changing the cookie format.

Sessions are invalidated by: expiry (SESSION_TTL_HOURS), rotating
SESSION_SECRET, changing the password hash, or changing the username.
"""
import hashlib
import hmac
import logging
from dataclasses import dataclass

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import HTTPException, Request, Response, status
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from app.settings import settings

logger = logging.getLogger(__name__)

COOKIE_NAME = "tevildo_session"
SESSION_VERSION = 1
REQUIRED_FACTORS = frozenset({"pwd"})  # Phase 9: {"pwd", "otp"}
MIN_SECRET_LENGTH = 32

_hasher = PasswordHasher()
# Verified when the username is wrong, so timing doesn't reveal valid usernames.
_DUMMY_HASH = _hasher.hash("tevildo-timing-equalizer")


class AuthConfigError(RuntimeError):
    pass


def check_auth_config() -> None:
    """Fail fast at startup when auth is not configured correctly."""
    missing = [
        name
        for name, value in (
            ("TEVILDO_USERNAME", settings.tevildo_username),
            ("TEVILDO_PASSWORD_HASH", settings.tevildo_password_hash),
            ("SESSION_SECRET", settings.session_secret),
        )
        if not value
    ]
    if missing:
        raise AuthConfigError(
            f"Auth is not configured; missing {', '.join(missing)}. "
            "Generate values with: python -m scripts.hash_password"
        )
    if not settings.tevildo_password_hash.get_secret_value().startswith("$argon2"):
        raise AuthConfigError(
            "TEVILDO_PASSWORD_HASH must be an argon2 hash: set only the value printed by "
            "scripts.hash_password, starting with $argon2 (not the NAME= prefix)"
        )
    if len(settings.session_secret.get_secret_value()) < MIN_SECRET_LENGTH:
        raise AuthConfigError(f"SESSION_SECRET must be at least {MIN_SECRET_LENGTH} characters")


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(settings.session_secret.get_secret_value(), salt="tevildo-session")


def _credential_fingerprint() -> str:
    """Changes whenever the password hash changes, invalidating old sessions."""
    return hashlib.sha256(settings.tevildo_password_hash.get_secret_value().encode()).hexdigest()[:16]


@dataclass(frozen=True)
class SessionInfo:
    username: str
    amr: tuple[str, ...]


def verify_credentials(username: str, password: str) -> bool:
    username_ok = hmac.compare_digest(username.encode(), settings.tevildo_username.encode())
    target = settings.tevildo_password_hash.get_secret_value() if username_ok else _DUMMY_HASH
    try:
        password_ok = _hasher.verify(target, password)
    except VerificationError:
        password_ok = False
    except InvalidHashError:
        logger.error("TEVILDO_PASSWORD_HASH is not a valid argon2 hash")
        password_ok = False
    return username_ok and password_ok


def issue_session(response: Response, amr: list[str]) -> None:
    token = _serializer().dumps({
        "v": SESSION_VERSION,
        "sub": settings.tevildo_username,
        "amr": amr,
        "cfp": _credential_fingerprint(),
    })
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


def clear_session(response: Response) -> None:
    response.delete_cookie(
        COOKIE_NAME,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


def read_session(token: str | None) -> SessionInfo | None:
    if not token:
        return None
    try:
        payload = _serializer().loads(token, max_age=settings.session_ttl_hours * 3600)
    except (SignatureExpired, BadSignature):
        return None
    if not isinstance(payload, dict) or payload.get("v") != SESSION_VERSION:
        return None
    if payload.get("sub") != settings.tevildo_username:
        return None
    if payload.get("cfp") != _credential_fingerprint():
        return None
    amr = payload.get("amr")
    if not isinstance(amr, list) or not REQUIRED_FACTORS.issubset(amr):
        return None
    return SessionInfo(username=payload["sub"], amr=tuple(amr))


def require_session(request: Request) -> SessionInfo:
    """FastAPI dependency: 401 unless the request carries a valid session cookie."""
    session = read_session(request.cookies.get(COOKIE_NAME))
    if session is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    return session
