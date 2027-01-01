"""Short-lived, visitor-scoped result sets. Never store conversations or search text."""

import hashlib
import os
import secrets
from urllib.parse import parse_qsl, urlencode

import redis.asyncio as redis
from starlette.requests import Request
from starlette.responses import JSONResponse


def client():
    return redis.Redis(
        host=os.getenv("REDIS_HOST", "localhost"),
        port=int(os.getenv("REDIS_PORT", "6379")),
        password=os.getenv("REDIS_PASSWORD") or None,
        db=int(os.getenv("RATE_LIMIT_REDIS_DB", "2")),
        socket_connect_timeout=1,
        socket_timeout=1,
        decode_responses=True,
    )


def key(visitor, token, q):
    return "research:" + hashlib.sha256(f"{visitor}\0{token}\0{q}".encode()).hexdigest()


async def save(visitor, q, ids):
    token = secrets.token_urlsafe(24)
    async with client() as db:
        name = key(visitor, token, q)
        await db.pipeline().rpush(name, *(ids or ["empty-" + token])).expire(name, 1800).execute()
    return token


async def resolve(visitor, token, q):
    async with client() as db:
        return await db.lrange(key(visitor, token, q), 0, 29)


class ResearchResults:
    """Run the same public search, facets and H3 filters over the shortlisted IDs."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (
            scope["type"] != "http"
            or scope["method"] != "GET"
            or b"research_set" not in scope["query_string"]
        ):
            return await self.app(scope, receive, send)
        req = Request(scope)
        token = req.query_params.get("research_set")
        if not token:
            return await self.app(scope, receive, send)
        visitor = req.headers.get("x-conversation-visitor")
        secret = os.getenv("CONVERSATION_PILOT_TOKEN")
        ids = []
        if (
            secret
            and visitor
            and os.getenv("CONVERSATION_ENABLED") == "true"
            and os.getenv("CONVERSATION_RESEARCH_ENABLED") == "true"
            and secrets.compare_digest(
                secret.encode(), req.headers.get("x-conversation-token", "").encode()
            )
        ):
            ids = await resolve(visitor, token, req.query_params.get("q", ""))
        if not ids:
            return await JSONResponse(
                {"detail": "Research results expired. Repeat the search."},
                410,
                headers={"Cache-Control": "private, no-store"},
            )(scope, receive, send)
        pairs = [
            (k, v)
            for k, v in parse_qsl(scope["query_string"].decode())
            if k not in ("q", "research_set") and "research_ids" not in k
        ]
        pairs.extend(("include_filters[research_ids][]", rid) for rid in ids)

        async def private(message):
            if message["type"] == "http.response.start":
                from starlette.datastructures import MutableHeaders

                MutableHeaders(scope=message)["Cache-Control"] = "private, no-store"
            await send(message)

        return await self.app(dict(scope, query_string=urlencode(pairs).encode()), receive, private)
