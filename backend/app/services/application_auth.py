"""Shared browser sessions and permission checks. No provider tokens in cookies."""

import hashlib
import json
import os
import re
import secrets
from functools import lru_cache
from typing import Annotated
from urllib.parse import unquote, urlsplit

import redis
from fastapi import Depends, HTTPException, Request
from sqlalchemy import create_engine, select
from sqlalchemy.exc import SQLAlchemyError

from db.auth_models import grants, users

COOKIE = "btaa_session_v2"
FLOW_COOKIE = "btaa_oidc_flow"
INVITE_COOKIE = "btaa_enrollment"
SESSION_TTL = 86400
FLOW_TTL = 600
HEADERS = {
    "Cache-Control": "private, no-store",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow",
}


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def namespace():
    value = os.getenv("AUTH_NAMESPACE", "")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", value):
        raise HTTPException(503, "Sign-in is not configured")
    # Client/origin scoping also protects deployments accidentally sharing Redis.
    return value


def base_url():
    value = os.getenv("AUTH_BASE_URL") or os.getenv("APPLICATION_URL", "")
    url = urlsplit(value)
    local = url.hostname in {"localhost", "127.0.0.1", "::1"}
    if (
        url.scheme not in {"http", "https"}
        or not url.netloc
        or url.username
        or url.password
        or url.path not in {"", "/"}
        or url.query
        or url.fragment
        or (url.scheme != "https" and not local)
        or (url.scheme != "https" and os.getenv("APP_ENV") == "production")
    ):
        raise HTTPException(503, "Sign-in is not configured")
    return f"{url.scheme}://{url.netloc}"


def key(kind, token):
    scope = digest(base_url() + "|" + os.getenv("CILOGON_CLIENT_ID", ""))[:16]
    return f"auth:{namespace()}:{scope}:{kind}:{digest(token)}"


def store():
    return redis.Redis(
        host=os.getenv("REDIS_HOST", "redis"),
        port=int(os.getenv("REDIS_PORT", "6379")),
        password=os.getenv("REDIS_PASSWORD"),
        db=int(os.getenv("REDIS_DB", "0")),
        decode_responses=True,
        socket_timeout=3,
        socket_connect_timeout=3,
    )


@lru_cache(maxsize=1)
def engine():
    from db.config import DATABASE_URL

    return create_engine(
        DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://"),
        pool_pre_ping=True,
        pool_timeout=5,
        connect_args={"connect_timeout": 5, "options": "-c statement_timeout=5000"},
        hide_parameters=True,
    )


def same_origin(request: Request):
    if request.headers.get("origin") != base_url():
        raise HTTPException(403, "Invalid request origin")


def safe_next(value):
    if not value or len(value) > 2048:
        return "/analytics"
    parsed = urlsplit(value)
    path = unquote(parsed.path)
    if (
        parsed.netloc
        or parsed.scheme
        or "\\" in unquote(value)
        or any(ord(c) < 32 for c in unquote(value))
        or any(p in {".", ".."} for p in path.split("/"))
        or not re.fullmatch(r"/(?:analytics(?:/[^/]*)*|analytics-reports/.*)", path)
        or path.rstrip("/") == "/analytics/login"
    ):
        return "/analytics"
    return parsed.path + ("?" + parsed.query if parsed.query else "")


def set_cookie(response, name, token, ttl):
    response.set_cookie(
        name,
        token,
        max_age=ttl,
        httponly=True,
        secure=base_url().startswith("https:"),
        samesite="lax",
        path="/",
    )


def clear_cookie(response, name):
    response.delete_cookie(
        name,
        path="/",
        httponly=True,
        secure=base_url().startswith("https:"),
        samesite="lax",
    )


def load_context(kind, token, consume=False):
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token or ""):
        return None
    raw = store().getdel(key(kind, token)) if consume else store().get(key(kind, token))
    try:
        return json.loads(raw) if raw else None
    except (ValueError, TypeError):
        return None


def save_context(kind, value, ttl):
    token = secrets.token_urlsafe(32)
    store().set(key(kind, token), json.dumps(value), ex=ttl)
    return token


def user_with_permissions(conn, user_id):
    row = (
        conn.execute(
            select(users).where(
                users.c.id == user_id,
                users.c.namespace == namespace(),
            )
        )
        .mappings()
        .first()
    )
    if not row:
        return None
    return dict(
        row,
        permissions=list(
            conn.execute(select(grants.c.permission).where(grants.c.user_id == user_id)).scalars()
        ),
    )


def require_user(request: Request):
    try:
        session = load_context("session", request.cookies.get(COOKIE))
        if not isinstance(session, dict):
            raise HTTPException(401, "Sign in to continue")
        with engine().connect() as conn:
            user = user_with_permissions(conn, session.get("user_id"))
        if not user or not user["active"]:
            raise HTTPException(403, "Access is not authorized")
        if session.get("version") != user["session_version"]:
            raise HTTPException(401, "Sign in to continue")
        return user
    except (redis.RedisError, SQLAlchemyError):
        raise HTTPException(503, "Sign-in is temporarily unavailable") from None


def require_permission(permission):
    def check(user: Annotated[dict, Depends(require_user)]):
        if permission not in user["permissions"]:
            raise HTTPException(403, "Access is not authorized")
        return user

    return check


def create_session(response, request, user):
    token = save_context(
        "session",
        {
            "user_id": user["id"],
            "version": user["session_version"],
        },
        SESSION_TTL,
    )
    old = request.cookies.get(COOKIE)
    if old:
        store().delete(key("session", old))
    set_cookie(response, COOKIE, token, SESSION_TTL)
    clear_cookie(response, "btaa_analytics_session")
