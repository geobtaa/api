"""Pilot-only conversational catalog endpoint."""

import asyncio
import hashlib
import json
import logging
import os
import secrets
import time

import anyio
import httpx
import redis.asyncio as redis
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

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


def failure_outcome(exc):
    if isinstance(exc, BudgetExceeded):
        return "budget"
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return "timeout"
    return "error"


class TurnLog:
    def __init__(self, provider):
        self.provider = provider
        self.start = time.monotonic()
        self.logged = False
        self.exception = None

    def finish(self, outcome):
        if self.logged:
            return
        self.logged = True
        usage = self.provider.usage
        exception = self.exception
        logger.info(
            "conversation outcome=%s duration_ms=%d calls=%d "
            "input=%d output=%d cost_nanodollars=%d budget_stop=%s%s",
            outcome,
            (time.monotonic() - self.start) * 1000,
            self.provider.requests_sent,
            usage.input_tokens,
            usage.output_tokens,
            usage.cost_nanodollars,
            str(self.provider.budget_stop).lower(),
            f" exception={exception}" if exception else "",
        )


class ConversationStream(StreamingResponse):
    def __init__(self, content, log):
        super().__init__(
            content,
            media_type="text/event-stream",
            headers={**PRIVATE, "X-Accel-Buffering": "no"},
        )
        self.log = log

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            # A disconnect during send leaves the generator suspended at yield.
            # If headers failed, it never started, so aclose alone cannot log it.
            with anyio.CancelScope(shield=True):
                await self.body_iterator.aclose()
            self.log.finish("cancelled")


BUDGET_MESSAGE = "Pilot budget reached. Use keyword search."
FAILURE_MESSAGE = "Search failed. Try again or use keyword search."


async def events(turn, theme, provider, log=None):
    """Deliver a single result after the public-record checks complete."""
    task = asyncio.create_task(respond(turn, theme, provider))
    outcome = "cancelled"
    try:
        yield "event: progress\ndata: {}\n\n"
        try:
            async with asyncio.timeout(38):
                reply = await task
        except Exception as exc:
            if log is not None:
                log.exception = type(exc).__name__
            detail = BUDGET_MESSAGE if isinstance(exc, BudgetExceeded) else FAILURE_MESSAGE
            yield "event: error\ndata: " + json.dumps({"detail": detail}) + "\n\n"
            outcome = failure_outcome(exc)
        else:
            yield "event: records\ndata: " + reply.model_dump_json() + "\n\n"
            outcome = reply.status
    finally:
        task.cancel()
        with anyio.CancelScope(shield=True):
            await asyncio.gather(task, return_exceptions=True)
        if log is not None:
            log.finish(outcome)


@router.post("/search/conversation", response_model=Reply, responses=COMMON_ERROR_RESPONSES)
async def converse(turn: Turn, request: Request, response: Response):
    """Search for public catalog records. Requires the private pilot token."""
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
    try:
        theme = parse_context(request.url.query)
        parse_context(turn.search_params)
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(422, "Invalid search parameters.", headers=PRIVATE) from exc
    provider = Provider()
    log = TurnLog(provider)
    outcome = "cancelled"
    stream = None
    limiting = True
    try:
        async with asyncio.timeout(38):
            await limit(visitor)
            limiting = False
            if "text/event-stream" in request.headers.get("accept", ""):
                stream = ConversationStream(events(turn, theme, provider, log), log)
                return stream
            reply = await respond(turn, theme, provider)
        outcome = reply.status
        return reply
    except Exception as exc:
        log.exception = type(exc).__name__
        outcome = failure_outcome(exc)
        if isinstance(exc, HTTPException):
            if limiting and exc.status_code == 429:
                outcome = "rate_limited"
            raise
        if isinstance(exc, BudgetExceeded):
            raise HTTPException(429, BUDGET_MESSAGE, headers=PRIVATE) from exc
        raise HTTPException(503, FAILURE_MESSAGE, headers=PRIVATE) from None
    finally:
        if stream is None:
            log.finish(outcome)
