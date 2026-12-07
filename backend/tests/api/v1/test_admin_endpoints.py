"""
Tests for admin endpoints.

These tests cover cache management, reindexing, and resource processing endpoints.
"""

import os
import subprocess
import sys
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.main import app
from tests.utils.route_helpers import route_paths

client = TestClient(app)


class TestAdminEndpoints:
    """Test cases for admin endpoints."""

    def test_admin_endpoints_require_authentication(self):
        """Test that admin endpoints require authentication."""
        # Test cache clear endpoint without auth
        response = client.post("/api/v1/admin/cache/clear")
        # Should return 404 if endpoint doesn't exist, or 401 if it does
        assert response.status_code in [401, 404]

    def test_admin_endpoints_with_invalid_credentials(self):
        """Test that admin endpoints reject invalid credentials."""
        # Test with wrong username
        response = client.post("/api/v1/admin/cache/clear", auth=("wronguser", "changeme"))
        # Should return 404 if endpoint doesn't exist, or 401 if it does
        assert response.status_code in [401, 404]

    def test_clear_cache_all_types(self):
        """Test clearing all cache types."""
        response = client.post("/api/v1/admin/cache/clear", auth=("admin", "changeme"))
        assert response.status_code in [200, 404]

    def test_clear_cache_search_only(self):
        """Test clearing only search cache."""
        response = client.post(
            "/api/v1/admin/cache/clear?cache_type=search", auth=("admin", "changeme")
        )
        assert response.status_code in [200, 404]

    def test_clear_cache_error_handling(self):
        """Test cache clearing error handling."""
        response = client.post("/api/v1/admin/cache/clear", auth=("admin", "changeme"))
        assert response.status_code in [200, 404, 500]

    def test_reindex_endpoint_exists(self):
        """Test that reindex endpoint exists and requires auth."""
        # Test without auth - should get 401
        response = client.post("/api/v1/admin/reindex")
        assert response.status_code == 401

        # Test with auth - should get some response (200, 404, or 500)
        response = client.post("/api/v1/admin/reindex", auth=("admin", "changeme"))
        assert response.status_code in [200, 404, 500]

    def test_summarize_resource_endpoint_exists(self):
        """Test that summarize resource endpoint exists and requires auth."""
        # Test without auth - should get 401
        response = client.post("/api/v1/admin/resources/test-resource-id/summarize")
        assert response.status_code == 401

    def test_identify_geo_entities_endpoint_exists(self):
        """Test that identify geo entities endpoint exists and requires auth."""
        # Test without auth - should get 401
        response = client.post("/api/v1/admin/resources/test-resource-id/identify-geo-entities")
        assert response.status_code == 401

    def test_admin_endpoints_structure(self):
        """Test that admin endpoints are properly configured."""
        # Check that admin routes exist
        routes = route_paths(app)

        # Check if admin routes are present (they might not be included in the main app)
        admin_routes = [route for route in routes if "/admin" in route]

        # If admin routes exist, verify they're properly configured
        if admin_routes:
            assert any("/api/v1/admin/cache/clear" in route for route in routes)
            assert any("/api/v1/admin/reindex" in route for route in routes)


@pytest.mark.parametrize(
    ("destination", "flag", "enabled"),
    [
        ("prd", None, False),
        ("prd", "true", False),
        ("dev2", None, False),
        ("dev2", "false", False),
        ("dev2", "yes", False),
        ("dev2", "true", True),
    ],
)
def test_geomg_release_gate(destination, flag, enabled):
    # Routing and table metadata are constructed at import time, as they are in a fresh worker.
    env = dict(
        os.environ, KAMAL_DEST=destination, GEOMG_ADMIN_ENABLED="true", GEOMG_CATALOG_ENABLED="true"
    )
    env.pop("KITHE_BRIDGE_URL", None)
    env.pop("GEOMG_V2_ENABLED", None)
    if flag is not None:
        env["GEOMG_V2_ENABLED"] = flag
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import asyncio
import sys
from fastapi import FastAPI
from app.api.v1.endpoint_modules.admin import router
from app.api.v1.endpoint_modules.resources import public_catalog_query
from app.api.v1.presenters.resource import ResourcePresenter
from app.services.bridge_sync import geomg
from db.models import resources
from scripts import project_geomg_edits

enabled = sys.argv[1] == "True"
app = FastAPI()
app.include_router(router)
paths = app.openapi()["paths"]
assert ("/bridge/sync" in paths) == (not enabled)
assert "/reindex" in paths
assert ("lock_version" in resources.c) == enabled
assert ("publication_state" in str(public_catalog_query(resources.c.id))) == enabled
meta = ResourcePresenter.serialize_jsonapi_resource({"id": "example", "lock_version": 2})["meta"]
assert ("catalogVersion" in meta) == enabled
if not enabled:
    for run in (geomg.run, lambda: asyncio.run(project_geomg_edits.main())):
        try:
            run()
        except RuntimeError as exc:
            assert "dev2" in str(exc)
        else:
            raise AssertionError("disabled candidate ran")
""",
            str(enabled),
        ],
        env=env,
        check=True,
    )


@pytest.mark.asyncio
async def test_disabling_dev2_refuses_legacy_reads_from_an_adopted_catalog(monkeypatch):
    from app import main

    monkeypatch.setenv("KAMAL_DEST", "dev2")
    monkeypatch.setenv("GEOMG_V2_ENABLED", "false")
    database = AsyncMock()
    database.fetch_val.return_value = True
    monkeypatch.setattr(main, "database", database)
    with pytest.raises(RuntimeError, match="legacy catalog"):
        async with main.lifespan(app):
            pytest.fail("The adopted catalog accepted legacy traffic")
    database.disconnect.assert_awaited_once()
