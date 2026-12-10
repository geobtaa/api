"""Resolve the visitor's IP address from a trusted proxy chain.

Per-IP quotas, API key IP allowlists, Turnstile verification and usage logs all
need the address of the visitor, not the address of a proxy, and must not let a
caller choose it by sending its own ``X-Forwarded-For`` header.

The chain is read from right to left: the immediate peer first, then each
``X-Forwarded-For`` entry that a proxy appended. Hops inside a trusted proxy
network are skipped. The first untrusted hop is the visitor. Anything to its
left was supplied by the visitor and is ignored, so this stays correct even if
an outer proxy starts preserving caller-supplied forwarding headers.

Trusted networks come from ``TRUSTED_PROXY_CIDRS`` (comma-separated CIDRs). The
default trusts loopback and private ranges, which covers the in-container
nginx hop and the Docker network that the edge proxy runs on. A deployment with
a proxy on a public address must add that address to the setting.

Uvicorn may already have replaced ``request.client`` with an address taken
from ``X-Forwarded-For``. It only does so when the real peer is loopback, which
is trusted here too, so the result is the same.
"""

from __future__ import annotations

import ipaddress
import logging
import os
from functools import lru_cache
from typing import Any, Optional

logger = logging.getLogger(__name__)

IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network
IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

DEFAULT_TRUSTED_PROXY_CIDRS = "127.0.0.0/8,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7"


@lru_cache(maxsize=8)
def _parse_networks(value: str) -> tuple[IPNetwork, ...]:
    networks: list[IPNetwork] = []
    for position, raw in enumerate(value.split(","), start=1):
        raw = raw.strip()
        if not raw:
            continue
        try:
            networks.append(ipaddress.ip_network(raw, strict=False))
        except ValueError:
            # Log the position only: never echo configuration values.
            logger.warning("Ignoring invalid TRUSTED_PROXY_CIDRS entry at position %d", position)
    return tuple(networks)


def trusted_proxy_networks() -> tuple[IPNetwork, ...]:
    """Return the configured trusted proxy networks."""
    return _parse_networks(os.getenv("TRUSTED_PROXY_CIDRS", DEFAULT_TRUSTED_PROXY_CIDRS))


def _parse_ip(value: str) -> Optional[IPAddress]:
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def _is_trusted(address: IPAddress, networks: tuple[IPNetwork, ...]) -> bool:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return any(address.version == net.version and address in net for net in networks)


def get_client_ip(request: Any) -> Optional[str]:
    """Return the visitor IP for ``request``, or ``None`` if it has no address."""
    hops: list[str] = []
    forwarded_for = request.headers.get("X-Forwarded-For")
    if forwarded_for:
        hops.extend(hop.strip() for hop in forwarded_for.split(","))

    client = getattr(request, "client", None)
    if client and client.host:
        hops.append(client.host)

    networks = trusted_proxy_networks()
    nearest_trusted: Optional[str] = None
    for hop in reversed(hops):
        address = _parse_ip(hop)
        if address is None:
            # A trusted proxy always writes an address. Anything else cannot be
            # attributed to a visitor, so fall back to the proxy that sent it.
            return nearest_trusted
        if not _is_trusted(address, networks):
            return str(address)
        nearest_trusted = str(address)

    # Every hop is inside a trusted network (for example, internal traffic).
    # The leftmost hop is then the original client.
    return nearest_trusted
