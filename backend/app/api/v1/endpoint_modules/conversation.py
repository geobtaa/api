"""Pilot-only conversational catalog endpoint."""

import asyncio
import hashlib
import logging
import os
import secrets
import time

import redis.asyncio as redis
from fastapi import APIRouter, HTTPException, Request, Response

from app.api.errors import COMMON_ERROR_RESPONSES
from app.services.conversation.catalog import parse_context
from app.services.conversation.provider import BudgetExceeded, Provider
from app.services.conversation.service import Reply, Turn, respond

router = APIRouter()
logger = logging.getLogger(__name__)
PRIVATE = {"Cache-Control": "private, no-store"}


async def limit(visitor: str):
    key = hashlib.sha256(visitor.encode()).hexdigest()
    async with redis.Redis(
        host=os.getenv("REDIS_HOST", "localhost"),
        port=int(os.getenv("REDIS_PORT", "6379")),
        password=os.getenv("REDIS_PASSWORD") or None,
        db=int(os.getenv("RATE_LIMIT_REDIS_DB", "2")),
        socket_connect_timeout=1,
        socket_timeout=1,
    ) as client:
        bucket = f"conversation:{key}:{int(time.time() // 60)}"
        count, _ = await client.pipeline().incr(bucket).expire(bucket, 65).execute()
        if count > 5:
            raise HTTPException(
                429, "Try again in a minute or use keyword search.", headers=PRIVATE
            )


@router.post("/search/conversation", response_model=Reply, responses=COMMON_ERROR_RESPONSES)
async def converse(turn: Turn, request: Request, response: Response):
    """Interpret a question and cite public records. Requires the private pilot token."""
    token = os.getenv("CONVERSATION_PILOT_TOKEN", "")
    if os.getenv("CONVERSATION_ENABLED") != "true" or not token:
        raise HTTPException(404, "Conversation is disabled.", headers=PRIVATE)
    if not secrets.compare_digest(
        request.headers.get("x-conversation-token", "").encode(), token.encode()
    ):
        raise HTTPException(403, "Pilot access required.", headers=PRIVATE)
    response.headers.update(PRIVATE)
    visitor = request.headers.get("x-conversation-visitor") or (
        request.client.host if request.client else "direct"
    )
    start = time.monotonic()
    provider = Provider()
    try:
        theme = parse_context(request.url.query)
        parse_context(turn.search_params)
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(422, "Invalid search parameters.", headers=PRIVATE) from exc
    try:
        async with asyncio.timeout(25):
            await limit(visitor)
            reply = await respond(turn, theme, provider)
        logger.info(
            "conversation outcome=%s duration_ms=%d input=%d output=%d cost_nanodollars=%d",
            reply.status,
            (time.monotonic() - start) * 1000,
            reply.usage.input_tokens,
            reply.usage.output_tokens,
            reply.usage.cost_nanodollars,
        )
        return reply
    except HTTPException:
        raise
    except BudgetExceeded as exc:
        raise HTTPException(
            429, "Daily pilot budget reached. Use keyword search.", headers=PRIVATE
        ) from exc
    except Exception as exc:
        logger.warning("Conversation unavailable: %s", type(exc).__name__)
        raise HTTPException(
            503, "Conversation unavailable. Try keyword search.", headers=PRIVATE
        ) from None
