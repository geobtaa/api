import asyncio
import json
import secrets
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import yaml
from dotenv import dotenv_values

from app.api.v1.endpoint_modules import conversation
from app.services.conversation import investigation, provider


def test_local_conversation_settings():
    root = Path(__file__).resolve().parents[3]
    example = dotenv_values(root / ".env.example", interpolate=False)
    services = yaml.safe_load((root / "docker-compose.yml").read_text())["services"]
    api = services["api"]["environment"]
    assert example["CONVERSATION_ENABLED"] == "false"
    names = {key for key in example if key.startswith("CONVERSATION_")}
    secrets = {
        "CONVERSATION_PILOT_TOKEN",
        "CONVERSATION_INVITE_CODE",
        "CONVERSATION_TEST_DATABASE_URL",
    }
    assert names == secrets | {"CONVERSATION_ENABLED", "CONVERSATION_DAILY_USD"}
    assert all(example[key] == "" for key in secrets)
    assert {entry for entry in api if entry.startswith("CONVERSATION_")} == {
        "CONVERSATION_PILOT_TOKEN=${CONVERSATION_PILOT_TOKEN:-}",
        "CONVERSATION_ENABLED=${CONVERSATION_ENABLED:-false}",
        "CONVERSATION_DAILY_USD=${CONVERSATION_DAILY_USD:-5}",
    }


@pytest.mark.asyncio
async def test_stream_progress_cancellation_and_budget(monkeypatch):
    blocked = asyncio.Event()
    cancelled = asyncio.Event()

    async def pending(*args, **kwargs):
        blocked.set()
        try:
            await asyncio.Future()
        finally:
            cancelled.set()

    monkeypatch.setattr(conversation, "respond", pending)
    stream = conversation.events(None, [], None)
    assert "progress" in await stream.__anext__()
    await blocked.wait()
    await stream.aclose()
    assert cancelled.is_set()
    monkeypatch.setattr(conversation, "respond", AsyncMock(side_effect=provider.BudgetExceeded))
    frames = [frame async for frame in conversation.events(None, [], None)]
    assert "budget" in json.loads(frames[-1].split("data: ")[1])["detail"]


@pytest.mark.asyncio
async def test_no_second_call_or_reservation(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", secrets.token_hex())
    monkeypatch.setenv("CONVERSATION_ENABLED", "true")
    reserve = AsyncMock()
    monkeypatch.setattr(provider, "reserve", reserve)
    p = provider.Provider()
    p.calls = 1
    with pytest.raises(provider.BudgetExceeded):
        await p.generate("Search", {}, investigation.Blueprint)
    reserve.assert_not_awaited()
    assert p.requests_sent == 0
