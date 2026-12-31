"""Offline image-search checks. These require neither model weights nor API credits."""

import hashlib
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest

from app.services.conversation import catalog, visual, visual_descriptions
from app.services.conversation.provider import Provider


def test_rank_combines_image_and_description_and_rejects_placeholder(monkeypatch):
    rows = [(key, "a", "ts", key) for key in ("photo", "caption", "placeholder", "other")]
    monkeypatch.setattr(
        visual, "read_index", lambda: (rows, np.array([[1, 0], [0, 1], [1, 0], [0, 1]]))
    )
    monkeypatch.setattr(visual, "text_vector", lambda q: np.array([1, 0]))
    descriptions = {"caption": ("A city panorama", np.array([0, 1])), "placeholder": ("", None)}
    assert [r[0] for r in visual.ranked_candidates("city", descriptions, [0, 1])] == [
        "caption",
        "photo",
    ]
    assert [r[0] for r in visual.ranked_candidates("city", descriptions, None)] == ["photo"]


def test_visual_requires_current_link_and_matching_bytes(monkeypatch):
    digest = hashlib.sha256(b"image").hexdigest()
    rows = [(i, i, "now", digest) for i in ("valid", "changed", "missing", "old")]
    db = MagicMock()
    db.connect.return_value.__enter__.return_value.execute.return_value = [
        ("valid", "valid", "now"),
        ("changed", "changed", "now"),
        ("old", "old", "then"),
    ]
    monkeypatch.setattr(visual, "sync_engine", db)
    monkeypatch.setattr(
        visual, "bodies", lambda _: {"valid": b"image", "changed": b"replacement", "old": b"image"}
    )
    assert visual.current_images(rows) == {"valid": b"image"}


@pytest.mark.asyncio
async def test_preview_checks_scope_before_image_access(monkeypatch, tmp_path):
    monkeypatch.setenv("CONVERSATION_VISUAL_DIR", str(tmp_path))
    visual.index_path().touch()
    monkeypatch.setattr(visual, "captions", lambda: {})
    monkeypatch.setattr(
        visual, "ranked_candidates", lambda *_: [("hidden", "asset", "ts", "digest")]
    )
    image_access = MagicMock()
    monkeypatch.setattr(visual, "current_images", image_access)
    eligible = AsyncMock(return_value=[])
    monkeypatch.setattr(catalog, "eligible_ids", eligible)
    scope = [("include_filters[schema_provider_s][]", "Library")]
    assert await visual.suggestions("river", scope, Provider()) == []
    eligible.assert_awaited_once_with(scope, ["hidden"])
    image_access.assert_not_called()


@pytest.mark.asyncio
async def test_description_dry_run_never_sends_images(monkeypatch):
    monkeypatch.setattr(catalog, "eligible_ids", AsyncMock(return_value=["x"]))
    prepare = MagicMock()
    monkeypatch.setattr(visual_descriptions, "prepare", prepare)
    p = AsyncMock()
    await visual_descriptions.describe(p, 1, apply=False, selected=["x"])
    prepare.assert_not_called()
    p.generate.assert_not_called()
    with pytest.raises(ValueError):
        await visual_descriptions.describe(p, 65, apply=True, selected=["x"])


def test_invalid_image_does_not_starve_later_batches(monkeypatch, tmp_path):
    monkeypatch.setenv("CONVERSATION_VISUAL_DIR", str(tmp_path))
    engine = MagicMock()
    engine.connect.return_value.__enter__.return_value.execute.return_value.all.return_value = [
        ("first", "a", "stamp"),
        ("second", "b", "stamp"),
    ]
    monkeypatch.setattr(visual, "sync_engine", engine)
    fetched = []

    def images(keys):
        fetched.extend(keys)
        return {k: b"broken" for k in keys}

    monkeypatch.setattr(visual, "bodies", images)
    for _ in range(3):
        visual.build(1, True)
    assert sorted(fetched) == ["a", "b"]


@pytest.mark.asyncio
async def test_revisit_rechecks_visibility_and_preserves_card_order(monkeypatch, tmp_path):
    import sqlite3

    monkeypatch.setenv("CONVERSATION_VISUAL_DIR", str(tmp_path))
    with sqlite3.connect(visual.index_path()) as db:
        db.execute(
            "CREATE TABLE previews(id TEXT PRIMARY KEY, asset TEXT, stamp TEXT, digest TEXT)"
        )
        db.executemany(
            "INSERT INTO previews VALUES(?, 'asset', 'stamp', ?)", [(k, k) for k in "abc"]
        )
    monkeypatch.setattr(catalog, "eligible_ids", AsyncMock(return_value=["a", "c"]))
    render = AsyncMock()
    monkeypatch.setattr(visual, "cards", render)
    await visual.revisit(["c", "b", "a"], [])
    assert [row[0] for row in render.await_args.args[0]] == ["c", "a"]
