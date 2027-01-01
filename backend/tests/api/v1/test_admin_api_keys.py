"""
Integration tests for admin API key and tier endpoints.
"""

import os
import time
from typing import Dict
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.api_usage_log_service import APIUsageLogService
from app.services.rate_limit_service import RateLimitService
from db.migrations.initialize_api_tiers import initialize_api_tiers

# Configure admin credentials for testing
os.environ.setdefault("ADMIN_USERNAME", "admin")
os.environ.setdefault("ADMIN_PASSWORD", "changeme")


def error_detail(response):
    payload = response.json()
    if "errors" in payload:
        return payload["errors"][0]["detail"]
    return payload["detail"]


@pytest.fixture
def admin_client() -> TestClient:
    """Test client using the main FastAPI app with all middleware and routes."""
    return TestClient(app)


@pytest.mark.integration
@pytest.mark.database
class TestAdminAPIKeysLifecycle:
    """End-to-end tests for API key lifecycle via admin endpoints."""

    def setup_method(self):
        # Seed service tiers in the test database (idempotent).
        # This must run in setup_method (not fixture) to ensure it happens
        # after database connection is established but before test runs.
        # Uses synchronous connection that commits, visible to all async sessions.
        initialize_api_tiers()
        self.auth = ("admin", "changeme")

    def test_list_tiers(self, admin_client: TestClient):
        """List service tiers to ensure the endpoint is wired."""
        response = admin_client.get("/api/v1/admin/api-tiers", auth=self.auth)
        assert response.status_code == 200
        data = response.json()
        assert "tiers" in data
        assert isinstance(data["tiers"], list)
        # Should at least contain the anonymous tier seeded by initialize_api_tiers
        tier_names = {t["tier_name"] for t in data["tiers"]}
        assert "anonymous" in tier_names

    def test_api_key_full_lifecycle(self, admin_client: TestClient):
        """Create, list, update, and revoke an API key via admin endpoints."""
        # Ensure tiers exist (idempotent, safe to call multiple times)
        # This uses synchronous connection that commits immediately
        initialize_api_tiers()

        # Verify tier exists before creating key (helps debug if tier lookup fails)
        tiers_resp = admin_client.get("/api/v1/admin/api-tiers", auth=self.auth)
        assert tiers_resp.status_code == 200
        tiers_data = tiers_resp.json()
        tier_names = {t["tier_name"] for t in tiers_data["tiers"]}
        assert "anonymous" in tier_names, f"Anonymous tier not found. Available tiers: {tier_names}"

        # 1. Create key for anonymous tier (exists in seed data)
        create_payload = {"tier_name": "anonymous", "name": "test-key"}
        create_resp = admin_client.post(
            "/api/v1/admin/api-keys",
            json=create_payload,
            auth=self.auth,
        )
        # If 400, check the error message to debug
        if create_resp.status_code != 200:
            error_data = create_resp.json()
            # More detailed error message
            pytest.fail(
                f"API key creation failed with status {create_resp.status_code}: {error_data}"
            )
        assert create_resp.status_code == 200
        created: Dict = create_resp.json()
        assert "api_key" in created  # plaintext key shown once
        assert created["tier_name"] == "anonymous"
        key_id = created["key_id"]

        # 2. List keys and confirm our key is present
        list_resp = admin_client.get("/api/v1/admin/api-keys", auth=self.auth)
        assert list_resp.status_code == 200
        listed = list_resp.json()
        assert "keys" in listed
        key_ids = [k["id"] for k in listed["keys"]]
        assert key_id in key_ids

        # 3. Update key: change name and (redundantly) keep same tier
        update_payload = {
            "tier_name": "anonymous",
            "name": "test-key-updated",
            "is_active": True,
        }
        update_resp = admin_client.patch(
            f"/api/v1/admin/api-keys/{key_id}",
            json=update_payload,
            auth=self.auth,
        )
        assert update_resp.status_code == 200
        update_data = update_resp.json()
        assert "message" in update_data

        # 4. Revoke key
        revoke_resp = admin_client.delete(
            f"/api/v1/admin/api-keys/{key_id}",
            auth=self.auth,
        )
        assert revoke_resp.status_code == 200
        revoke_data = revoke_resp.json()
        assert "message" in revoke_data

    def test_create_api_key_with_ip_whitelist(self, admin_client: TestClient):
        """Test creating an API key with IP whitelist."""
        initialize_api_tiers()

        create_payload = {
            "tier_name": "anonymous",
            "name": "test-key-with-ips",
            "allowed_ips": ["192.168.1.1", "10.0.0.1"],
        }
        create_resp = admin_client.post(
            "/api/v1/admin/api-keys",
            json=create_payload,
            auth=self.auth,
        )
        assert create_resp.status_code == 200
        created = create_resp.json()
        assert "api_key" in created
        key_id = created["key_id"]

        # Verify IP whitelist is stored
        list_resp = admin_client.get("/api/v1/admin/api-keys", auth=self.auth)
        assert list_resp.status_code == 200
        listed = list_resp.json()
        key = next(k for k in listed["keys"] if k["id"] == key_id)
        assert key["allowed_ips"] == ["192.168.1.1", "10.0.0.1"]

    def test_create_api_key_with_invalid_ip(self, admin_client: TestClient):
        """Test creating an API key with invalid IP address."""
        initialize_api_tiers()

        create_payload = {
            "tier_name": "anonymous",
            "name": "test-key-invalid-ip",
            "allowed_ips": ["invalid-ip-address"],
        }
        create_resp = admin_client.post(
            "/api/v1/admin/api-keys",
            json=create_payload,
            auth=self.auth,
        )
        assert create_resp.status_code == 400
        assert "Invalid IP address" in error_detail(create_resp)

    def test_update_api_key_ip_whitelist(self, admin_client: TestClient):
        """Test updating an API key's IP whitelist."""
        initialize_api_tiers()

        # Create key without IP restriction
        create_payload = {"tier_name": "anonymous", "name": "test-key"}
        create_resp = admin_client.post(
            "/api/v1/admin/api-keys",
            json=create_payload,
            auth=self.auth,
        )
        assert create_resp.status_code == 200
        key_id = create_resp.json()["key_id"]

        # Update with IP whitelist
        update_payload = {"allowed_ips": ["192.168.1.100"]}
        update_resp = admin_client.patch(
            f"/api/v1/admin/api-keys/{key_id}",
            json=update_payload,
            auth=self.auth,
        )
        assert update_resp.status_code == 200

        # Verify IP whitelist is updated
        list_resp = admin_client.get("/api/v1/admin/api-keys", auth=self.auth)
        key = next(k for k in list_resp.json()["keys"] if k["id"] == key_id)
        assert key["allowed_ips"] == ["192.168.1.100"]

    def test_browser_registration_requires_configured_tier(self, admin_client, monkeypatch):
        from app.api.v1.endpoint_modules import admin
        from app.services import api_key_service

        monkeypatch.setattr(admin, "ORIGIN_TIER", "absent_browser_tier")
        monkeypatch.setattr(api_key_service, "ORIGIN_TIER", "absent_browser_tier")
        response = admin_client.post(
            "/api/v1/admin/api-key-origins",
            json={
                "origin": "https://maps.example.edu",
                "name": "Maps",
                "owner_email": "maps@example.edu",
            },
            auth=self.auth,
        )
        assert response.status_code == 409
        assert "positive requests_per_minute" in error_detail(response)

    def test_registered_origin_quota(self, admin_client, monkeypatch):
        origin = f"https://app-{uuid4().hex}.example.edu"
        payload = {"origin": origin, "owner_email": "owner@example.edu", "name": "Member maps"}
        route = "/api/v1/admin/api-key-origins"
        assert admin_client.post(route, json=payload).status_code == 401
        created = admin_client.post(route, json=payload, auth=self.auth)
        assert created.status_code == 201
        key_id = created.json()["key_id"]
        assert created.json() == {
            "origin": origin,
            "key_id": key_id,
            "tier_name": "btaa_browser_origin",
        }
        assert admin_client.post(route, json=payload, auth=self.auth).status_code == 409
        listed = admin_client.get("/api/v1/admin/api-keys", auth=self.auth).json()["keys"]
        record = next(row for row in listed if row["id"] == key_id)
        assert (record["origin"], record["owner_email"]) == (origin, payload["owner_email"])

        limiter = AsyncMock(return_value=(True, 119, 1800000000))
        monkeypatch.setattr(RateLimitService, "check_rate_limit", limiter)
        monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
        headers = {"Origin": origin, "X-Force-RateLimit": "1"}
        url = "/api/v1/"
        usage = AsyncMock()
        monkeypatch.setattr(APIUsageLogService, "log_request", usage)
        preflight = admin_client.options(
            url, headers={**headers, "Access-Control-Request-Method": "GET"}
        )
        assert preflight.status_code == 200
        limiter.assert_not_awaited()
        usage.assert_not_awaited()
        # Requests reach uvicorn from the in-container nginx on loopback, with
        # X-Forwarded-For "<visitor>, <kamal-proxy>". A leading caller-supplied
        # entry must not change the bucket (#583).
        proxied_client = TestClient(app, client=("127.0.0.1", 50000))
        for ip in ["192.0.2.1", "192.0.2.2"]:
            forwarded_for = f"203.0.113.9, {ip}, 172.18.0.5"
            response = proxied_client.get(
                url, headers={**headers, "X-Forwarded-For": forwarded_for}
            )
            assert response.headers["X-RateLimit-Limit"] == "120"
            assert usage.await_args.kwargs["registered_origin"] == origin
            assert usage.await_args.kwargs["api_key_id"] == key_id
        bucket_a, bucket_b = [call.args[1] for call in limiter.await_args_list]
        assert bucket_a.endswith(":192.0.2.1")
        assert bucket_b == bucket_a.removesuffix("192.0.2.1") + "192.0.2.2"
        assert limiter.await_args.args[0] == "btaa_browser_origin"
        assert limiter.await_args.args[1].startswith(record["key_hash"][:16])

        listed = admin_client.get("/api/v1/admin/api-keys", auth=self.auth).json()["keys"]
        assert next(row for row in listed if row["id"] == key_id)["last_used_at"]
        assert (
            admin_client.patch(
                f"/api/v1/admin/api-keys/{key_id}",
                json={"allowed_ips": ["192.0.2.99"]},
                auth=self.auth,
            ).status_code
            == 200
        )

        reset = int(time.time()) + 35

        def check_bucket(tier, identifier, limit):
            return (False, 0, reset) if identifier == bucket_a else (True, limit - 1, reset)

        limiter.side_effect = check_bucket
        limited = proxied_client.get(
            url, headers={**headers, "X-Forwarded-For": "203.0.113.9, 192.0.2.1, 172.18.0.5"}
        )
        assert limited.status_code == 429
        assert usage.await_args.kwargs["registered_origin"] == origin
        assert limited.headers["X-RateLimit-Limit"] == "120"
        assert limited.headers["X-RateLimit-Reset"] == str(reset)
        assert 0 < int(limited.headers["Retry-After"]) <= 35
        assert limited.json()["retry_after"] == int(limited.headers["Retry-After"])
        assert "access-control-allow-origin" in limited.headers
        assert "X-RateLimit-Remaining" in limited.headers["access-control-expose-headers"]
        other = proxied_client.get(
            url, headers={**headers, "X-Forwarded-For": "203.0.113.9, 192.0.2.2, 172.18.0.5"}
        )
        assert other.status_code == 200
        assert other.headers["X-RateLimit-Limit"] == "120"
        limiter.side_effect = None
        limiter.return_value = (True, 9, 1800000000)
        for extra in [{"Origin": origin + ".example.com"}, {"X-API-Key": "invalid"}]:
            assert (
                admin_client.get(url, headers={**headers, **extra}).headers["X-RateLimit-Limit"]
                == "10"
            )
        explicit_key = admin_client.post(
            "/api/v1/admin/api-keys", auth=self.auth, json={"tier_name": "general_registered"}
        ).json()["api_key"]
        explicit = admin_client.get(url, headers={**headers, "X-API-Key": explicit_key})
        assert explicit.headers["X-RateLimit-Limit"] == "100"
        referrer_only = admin_client.get(
            url, headers={"Referer": origin + "/", "X-Force-RateLimit": "1"}
        )
        assert referrer_only.headers["X-RateLimit-Limit"] == "10"
        revoked = admin_client.delete(f"/api/v1/admin/api-keys/{key_id}", auth=self.auth)
        assert revoked.status_code == 200
        assert admin_client.get(url, headers=headers).headers["X-RateLimit-Limit"] == "10"
