from types import SimpleNamespace

import pytest

from app.services.client_ip import get_client_ip

VISITOR = "198.51.100.7"
KAMAL_PROXY = "172.18.0.5"


def _request(forwarded_for=None, peer="127.0.0.1"):
    headers = {}
    if forwarded_for is not None:
        headers["X-Forwarded-For"] = forwarded_for
    client = SimpleNamespace(host=peer) if peer else None
    return SimpleNamespace(headers=headers, client=client)


@pytest.fixture(autouse=True)
def _default_trusted_networks(monkeypatch):
    monkeypatch.delenv("TRUSTED_PROXY_CIDRS", raising=False)


def test_production_chain_returns_visitor():
    # kamal-proxy writes the visitor; nginx appends kamal-proxy; uvicorn sees loopback.
    request = _request(f"{VISITOR}, {KAMAL_PROXY}")
    assert get_client_ip(request) == VISITOR


@pytest.mark.parametrize(
    "spoofed",
    ["203.0.113.1", "10.0.0.9", "127.0.0.1", "not-an-ip", "203.0.113.1, 203.0.113.2"],
)
def test_caller_supplied_entries_left_of_visitor_are_ignored(spoofed):
    # Even if an edge proxy preserved caller-supplied headers, the visitor stays the same.
    request = _request(f"{spoofed}, {VISITOR}, {KAMAL_PROXY}")
    assert get_client_ip(request) == VISITOR


def test_direct_untrusted_peer_ignores_forwarded_for():
    request = _request("203.0.113.1", peer=VISITOR)
    assert get_client_ip(request) == VISITOR


def test_uvicorn_rewritten_peer_still_resolves_visitor():
    # Uvicorn trusts 127.0.0.1 and rewrites request.client to the kamal-proxy address.
    request = _request(f"{VISITOR}, {KAMAL_PROXY}", peer=KAMAL_PROXY)
    assert get_client_ip(request) == VISITOR


def test_all_trusted_hops_returns_leftmost():
    request = _request("10.1.2.3, 172.18.0.5")
    assert get_client_ip(request) == "10.1.2.3"


def test_unparseable_hop_falls_back_to_nearest_proxy():
    request = _request(f"garbage, {KAMAL_PROXY}")
    assert get_client_ip(request) == KAMAL_PROXY


def test_no_forwarded_for_uses_peer():
    assert get_client_ip(_request(peer=VISITOR)) == VISITOR


def test_no_address_returns_none():
    assert get_client_ip(_request(peer=None)) is None


def test_ipv6_visitor_and_mapped_ipv4_proxy():
    request = _request("2001:db8::1, ::ffff:172.18.0.5")
    assert get_client_ip(request) == "2001:db8::1"


def test_public_proxy_must_be_configured(monkeypatch):
    request = _request(f"{VISITOR}, 192.0.2.50", peer="127.0.0.1")
    assert get_client_ip(request) == "192.0.2.50"

    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "127.0.0.0/8,192.0.2.0/24")
    assert get_client_ip(request) == VISITOR


def test_invalid_trusted_cidr_is_ignored_without_logging_value(monkeypatch, caplog):
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "127.0.0.0/8,secret-looking-value,192.0.2.0/24")
    request = _request(f"{VISITOR}, 192.0.2.50")

    with caplog.at_level("WARNING", logger="app.services.client_ip"):
        assert get_client_ip(request) == VISITOR

    assert "position 2" in caplog.text
    assert "secret-looking-value" not in caplog.text
