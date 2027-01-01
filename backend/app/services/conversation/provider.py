"""Bounded OpenAI calls shared by search and the optional dictionary experiment."""

import json
import os
from datetime import UTC, datetime
from decimal import Decimal

import httpx
from pydantic import BaseModel
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert

from db.models import conversation_backfill_spend as backfills
from db.models import conversation_spend as daily
from db.session import async_session

# Nanodollars per token. Keep these paired with the fixed model IDs.
MODEL = "gpt-5.4-mini-2026-03-17"
EMBEDDING_MODEL = "text-embedding-3-small"
INPUT, OUTPUT, EMBED = 750, 4500, 20
BILLION = 10**9
MAX_RECORD_REVIEWS = 8
MAX_GENERAL_CALLS = 6
HYBRID_RECORD_REVIEWS = MAX_RECORD_REVIEWS + 4


def review_limit():
    if os.getenv("CONVERSATION_HYBRID_EVIDENCE") == "true":
        return HYBRID_RECORD_REVIEWS
    return MAX_RECORD_REVIEWS


class Unavailable(Exception):
    """The caller can still use ordinary catalog search."""


class BudgetExceeded(Unavailable):
    pass


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    cost_nanodollars: int = 0


async def reserve(amount: int, backfill=False):
    spend = backfills if backfill else daily
    cap = int(
        Decimal(
            os.getenv("CONVERSATION_BACKFILL_USD", "0")
            if backfill
            else os.getenv("CONVERSATION_DAILY_USD", "5")
        )
        * BILLION
    )
    if amount <= 0 or amount > cap:
        raise BudgetExceeded
    day = datetime(1970, 1, 1, tzinfo=UTC).date() if backfill else datetime.now(UTC).date()
    statement = insert(spend).values(day=day, nanodollars=amount)
    total = spend.c.nanodollars + amount
    statement = statement.on_conflict_do_update(
        index_elements=[spend.c.day], set_={"nanodollars": total}, where=total <= cap
    ).returning(spend.c.day)
    async with async_session.begin() as session:
        if (await session.execute(statement)).scalar_one_or_none() is None:
            raise BudgetExceeded
    return day


async def reconcile(day, reserved: int, actual: int, backfill=False):
    spend = backfills if backfill else daily
    async with async_session.begin() as session:
        await session.execute(
            update(spend)
            .where(spend.c.day == day)
            .values(nanodollars=spend.c.nanodollars - reserved + actual)
        )


def input_bound(payload: dict) -> int:
    # Byte-level tokens can't exceed the UTF-8 byte count. Allow for protocol framing.
    return len(json.dumps(payload, ensure_ascii=False).encode()) + 2048


class Provider:
    def __init__(self, *, backfill=False):
        self.backfill = backfill
        self.calls = 0
        self.record_calls = 0
        self.usage = Usage()

    async def _call(self, endpoint: str, payload: dict, *, record_review=False) -> dict:
        key = os.getenv("OPENAI_API_KEY")
        if not key or os.getenv("CONVERSATION_ENABLED") != "true":
            raise Unavailable
        price = EMBED if endpoint == "embeddings" else INPUT
        bound = input_bound(payload) * price + payload.get("max_output_tokens", 0) * OUTPUT
        # Reserve before opening a connection. Timeouts and uncertain outcomes retain
        # the full reservation. No open transaction while waiting on the provider.
        # Count before the first await, including timed-out reviews. Review
        # calls share this provider's usage, reservation and daily dollar cap.
        if record_review:
            if self.record_calls >= review_limit():
                raise BudgetExceeded
            self.record_calls += 1
        elif not self.backfill and self.calls - self.record_calls >= MAX_GENERAL_CALLS:
            raise BudgetExceeded
        self.calls += 1
        day = await reserve(bound, True) if self.backfill else await reserve(bound)
        async with httpx.AsyncClient(timeout=12) as client:
            response = await client.post(
                "https://api.openai.com/v1/" + endpoint,
                headers={"Authorization": "Bearer " + key},
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
        usage = data["usage"]
        inputs = int(usage["prompt_tokens"] if endpoint == "embeddings" else usage["input_tokens"])
        outputs = 0 if endpoint == "embeddings" else int(usage["output_tokens"])
        if inputs < 1 or outputs < 0:
            raise Unavailable
        actual = inputs * price + outputs * OUTPUT
        if self.backfill:
            await reconcile(day, bound, actual, True)
        else:
            await reconcile(day, bound, actual)
        self.usage.input_tokens += inputs
        self.usage.output_tokens += outputs
        self.usage.cost_nanodollars += actual
        return data

    async def generate(
        self,
        instructions: str,
        context: dict,
        schema: type[BaseModel],
        *,
        preview: str | None = None,
        record_review: bool = False,
    ):
        content = json.dumps(context, ensure_ascii=False)
        if preview:
            content = [
                {
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": content},
                        {"type": "input_image", "image_url": preview, "detail": "high"},
                    ],
                }
            ]
        data = await self._call(
            "responses",
            {
                "model": MODEL,
                "store": False,
                "max_output_tokens": 1200 if record_review else 900,
                "instructions": instructions,
                "input": content,
                "text": {
                    "format": {
                        "type": "json_schema",
                        "name": schema.__name__,
                        "strict": True,
                        "schema": schema.model_json_schema(),
                    }
                },
            },
            record_review=record_review,
        )
        if data.get("status") == "completed":
            for item in data["output"]:
                for part in item.get("content", []):
                    if part["type"] == "output_text":
                        return schema.model_validate_json(part["text"])
        raise Unavailable

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts or len(texts) > 32 or any(not t or len(t.encode()) > 8000 for t in texts):
            raise ValueError("Invalid embedding batch")
        data = await self._call(
            "embeddings", {"model": EMBEDDING_MODEL, "input": texts, "dimensions": 512}
        )
        vectors = sorted(data["data"], key=lambda row: row["index"])
        if [row["index"] for row in vectors] != list(range(len(texts))):
            raise Unavailable
        return [row["embedding"] for row in vectors]
