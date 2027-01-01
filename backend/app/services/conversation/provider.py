"""Reserve and reconcile at most one planner call per turn."""

import json
import os
from datetime import UTC, datetime
from decimal import Decimal

import httpx
from pydantic import BaseModel
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert

from db.models import conversation_spend as daily
from db.session import async_session

# Nanodollars per token. Keep these paired with the fixed model IDs.
MODEL = "gpt-5.4-mini-2026-03-17"
INPUT, OUTPUT = 750, 4500
BILLION = 10**9
MAX_CALLS = 1


class Unavailable(Exception):
    """The caller can still use ordinary catalog search."""


class BudgetExceeded(Unavailable):
    pass


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    cost_nanodollars: int = 0


async def reserve(amount: int):
    cap = int(Decimal(os.getenv("CONVERSATION_DAILY_USD", "5")) * BILLION)
    if amount <= 0 or amount > cap:
        raise BudgetExceeded
    day = datetime.now(UTC).date()
    statement = insert(daily).values(day=day, nanodollars=amount)
    total = daily.c.nanodollars + amount
    statement = statement.on_conflict_do_update(
        index_elements=[daily.c.day], set_={"nanodollars": total}, where=total <= cap
    ).returning(daily.c.day)
    async with async_session.begin() as session:
        if (await session.execute(statement)).scalar_one_or_none() is None:
            raise BudgetExceeded
    return day


async def reconcile(day, reserved: int, actual: int):
    async with async_session.begin() as session:
        await session.execute(
            update(daily)
            .where(daily.c.day == day)
            .values(nanodollars=daily.c.nanodollars - reserved + actual)
        )


def input_bound(payload: dict) -> int:
    # Byte-level tokens can't exceed the UTF-8 byte count. Allow for protocol framing.
    return len(json.dumps(payload, ensure_ascii=False).encode()) + 2048


class Provider:
    def __init__(self):
        self.calls = 0
        self.requests_sent = 0
        self.budget_stop = False
        self.usage = Usage()

    async def _call(self, payload: dict) -> dict:
        key = os.getenv("OPENAI_API_KEY")
        if not key or os.getenv("CONVERSATION_ENABLED") != "true":
            raise Unavailable
        bound = input_bound(payload) * INPUT + payload.get("max_output_tokens", 0) * OUTPUT
        # Reserve before opening a connection. Timeouts and uncertain outcomes retain
        # the full reservation. No open transaction while waiting on the provider.
        if self.calls >= MAX_CALLS:
            raise BudgetExceeded
        self.calls += 1
        try:
            day = await reserve(bound)
        except BudgetExceeded:
            self.budget_stop = True
            raise
        async with httpx.AsyncClient(timeout=12) as client:
            # A rejected reservation uses a call slot but sends no request.
            self.requests_sent += 1
            response = await client.post(
                "https://api.openai.com/v1/responses",
                headers={"Authorization": "Bearer " + key},
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
        usage = data["usage"]
        inputs = int(usage["input_tokens"])
        outputs = int(usage["output_tokens"])
        if inputs < 1 or outputs < 0:
            raise Unavailable
        actual = inputs * INPUT + outputs * OUTPUT
        # Preserve reported usage even if cancellation interrupts reconciliation.
        self.usage.input_tokens += inputs
        self.usage.output_tokens += outputs
        self.usage.cost_nanodollars += actual
        await reconcile(day, bound, actual)
        return data

    async def generate(
        self,
        instructions: str,
        context: dict,
        schema: type[BaseModel],
    ):
        content = json.dumps(context, ensure_ascii=False)
        data = await self._call(
            {
                "model": MODEL,
                "store": False,
                "max_output_tokens": 900,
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
        )
        if data.get("status") == "completed":
            for item in data["output"]:
                for part in item.get("content", []):
                    if part["type"] == "output_text":
                        return schema.model_validate_json(part["text"])
        raise Unavailable
