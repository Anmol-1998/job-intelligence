import base64
import hashlib
import hmac
import json
import secrets
import uuid
import ipaddress
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from job_intelligence.config import get_settings
from job_intelligence import models
from job_intelligence.db import get_db
from sqlalchemy import func, select
from sqlalchemy.orm import Session

bearer = HTTPBearer(auto_error=False)
SESSION_COOKIE = "job_intelligence_session"
PASSWORD_ITERATIONS = 600_000
DUMMY_PASSWORD_HASH = "pbkdf2_sha256$600000$am9iLWludGVsLWR1bW15IQ==$AJkQGKOVqI_wxUWzJ3NsGfyUwrCSUbVcSiK__iyLmN0="


def require_api_token(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> None:
    expected = get_settings().api_token
    if not expected:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="API token is not configured")
    if credentials is None or credentials.scheme.lower() != "bearer" or not secrets.compare_digest(credentials.credentials, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or missing API token")


def hash_password(password: str) -> str:
    if len(password) < 12:
        raise ValueError("Password must contain at least 12 characters")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PASSWORD_ITERATIONS)
    return f"pbkdf2_sha256${PASSWORD_ITERATIONS}${base64.urlsafe_b64encode(salt).decode()}${base64.urlsafe_b64encode(digest).decode()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt, expected = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256": return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), base64.urlsafe_b64decode(salt), int(iterations))
        return hmac.compare_digest(actual, base64.urlsafe_b64decode(expected))
    except (ValueError, TypeError):
        return False


def _sign(payload: str) -> str:
    secret = get_settings().ui_session_secret
    if len(secret) < 32: raise RuntimeError("JOB_INTELLIGENCE_UI_SESSION_SECRET must be at least 32 characters")
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()


def create_session(user: models.User) -> tuple[str, str]:
    csrf = secrets.token_urlsafe(24)
    data = {"uid": str(user.id), "ver": user.session_version, "exp": int((datetime.now(timezone.utc) + timedelta(
        hours=get_settings().ui_session_hours)).timestamp()), "csrf": csrf}
    payload = base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode()).decode().rstrip("=")
    return f"{payload}.{_sign(payload)}", csrf


def _decode_session(token: str) -> dict | None:
    try:
        payload, signature = token.rsplit(".", 1)
        if not hmac.compare_digest(signature, _sign(payload)): return None
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        if int(data["exp"]) <= int(datetime.now(timezone.utc).timestamp()): return None
        uuid.UUID(data["uid"])
        return data
    except (ValueError, TypeError, KeyError, json.JSONDecodeError, RuntimeError):
        return None


def require_ui_user(request: Request, db: Session = Depends(get_db)) -> models.User:
    data = _decode_session(request.cookies.get(SESSION_COOKIE, ""))
    user = db.get(models.User, uuid.UUID(data["uid"])) if data else None
    if user is None or not user.is_active or user.session_version != data.get("ver"):
        raise HTTPException(status_code=303, detail="Authentication required", headers={"Location": "/login"})
    request.state.current_user, request.state.csrf_token = user, data["csrf"]
    if user.must_change_password and request.url.path not in ("/ui/account/password", "/logout"):
        raise HTTPException(status_code=303, detail="Password change required",
            headers={"Location": "/ui/account/password"})
    return user


def require_admin(user: models.User = Depends(require_ui_user)) -> models.User:
    if user.role != "ADMIN": raise HTTPException(403, "Administrator access required")
    return user


async def require_csrf(request: Request, user: models.User = Depends(require_ui_user)) -> models.User:
    body = (await request.body()).decode("utf-8")
    from urllib.parse import parse_qs
    supplied = request.headers.get("X-CSRF-Token") or parse_qs(body, keep_blank_values=True).get("csrf_token", [""])[-1]
    if not supplied or not secrets.compare_digest(supplied, request.state.csrf_token):
        raise HTTPException(403, "The form expired or could not be verified. Refresh and try again.")
    return user


def find_user_by_email(db: Session, email: str) -> models.User | None:
    return db.scalar(select(models.User).where(func.lower(models.User.email) == email.strip().casefold()))


def validate_public_https_url(value: str) -> str:
    parsed = urlsplit(value.strip())
    host = (parsed.hostname or "").rstrip(".").casefold()
    if parsed.scheme.casefold() != "https" or not host or parsed.username or parsed.password:
        raise ValueError("Outbound URLs must be absolute public HTTPS URLs without credentials")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise ValueError("Local or internal outbound hosts are prohibited")
    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        address = None
    if address and not address.is_global:
        raise ValueError("Private, loopback, link-local, and reserved outbound addresses are prohibited")
    if parsed.port not in (None, 443):
        raise ValueError("Non-standard outbound HTTPS ports are prohibited")
    return value.strip()
