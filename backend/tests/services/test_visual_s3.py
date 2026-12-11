import asyncio
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine, select

from app.services import visual_asset_cache as cache
from app.services import visual_s3
from db.models import generated_visual_assets as assets
from scripts.migrate_visual_assets_s3 import migrate


def test_cutover_preserves_source_hashes_and_refuses_corrupt_remote(monkeypatch):
    engine = create_engine("sqlite://")
    assets.create(engine)
    body = b"test rendition"
    old_hash = "legacy-url-hash"
    with engine.begin() as conn:
        conn.execute(
            assets.insert().values(
                asset_hash=old_hash,
                asset_kind="thumbnail",
                byte_size=len(body),
                content_type="image/png",
                body=body,
            )
        )
    remote = {}

    def put(data, media):
        remote["visuals/test"] = (data, media)
        return "visuals/test"

    monkeypatch.setattr(visual_s3, "put", put)
    monkeypatch.setattr(visual_s3, "get", remote.__getitem__)
    monkeypatch.setenv("VISUAL_ASSET_DURABLE_STORE", "s3")
    monkeypatch.setattr(cache, "_sync_engine", lambda: engine)
    with pytest.raises(ValueError, match="Copy and verify"):
        migrate(engine, "retire")
    assert migrate(engine, "copy")["processed"] == 1
    assert migrate(engine, "copy")["processed"] == 0
    remote["visuals/test"] = (b"different", "image/png")
    with pytest.raises(ValueError, match="verification failed"):
        migrate(engine, "retire")
    with engine.connect() as conn:
        assert conn.scalar(select(assets.c.body)) == body
    remote["visuals/test"] = (body, "image/png")
    assert migrate(engine, "retire")["database_bodies"] == 0
    assert cache.get_durable_visual_asset(old_hash) == (body, "image/png")
    assert migrate(engine, "retire")["processed"] == 0
    engine.dispose()


def test_direct_delivery_does_not_proxy_bytes(monkeypatch):
    from starlette.requests import Request

    from app.api.v1.endpoint_modules import static_maps, thumbnails

    monkeypatch.setenv("VISUAL_ASSET_DURABLE_STORE", "s3")
    monkeypatch.setenv("VISUAL_ASSET_PUBLIC_BASE", "https://images.example.test")
    request = Request({"type": "http", "headers": []})
    for module, handler in [
        (thumbnails, thumbnails.get_thumbnail),
        (static_maps, static_maps.get_static_map_asset),
    ]:
        lookup = Mock(return_value="visuals/11/" + "1" * 64)
        monkeypatch.setattr(module, "delivery_key", lookup)
        result = asyncio.run(handler("1" * 64, request))
        assert result.status_code == 302 and not result.body
        assert result.headers["location"].startswith("https://images.example.test/visuals/")
        lookup.assert_called_once_with("1" * 64)


def test_visual_redirect_only_signs_immutable_visual_objects(monkeypatch):
    monkeypatch.setenv("VISUAL_ASSET_PUBLIC_BASE", "https://images.example.test")
    for key in ("originals/private", "visuals/00/" + "f" * 64, "visuals/../originals/private"):
        with pytest.raises(ValueError, match="Invalid public visual"):
            visual_s3.location(key)
    key = "visuals/pending/ab/" + "ab" * 32
    assert visual_s3.location(key) == "https://images.example.test/" + key
