"""Where a URL points, decided from its text alone (ADR 0006).

Client data may only travel to this machine or the firm's own network, so the
local model client refuses any other host before it opens a socket. The check
never resolves a name: a hostname can resolve anywhere, so every name that is
not ``localhost`` is ``"name"`` and is refused like a public address.
"""

import ipaddress
from typing import Literal
from urllib.parse import urlsplit

HostKind = Literal["loopback", "private", "public", "name", "invalid"]

_SCHEMES = frozenset({"http", "https"})

_LOOPBACK = (ipaddress.ip_network("127.0.0.0/8"), ipaddress.ip_network("::1/128"))
_PRIVATE = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("fc00::/7"),
)
"""Exactly the networks the decision names; ``is_private`` would also accept
documentation, benchmarking and carrier-grade NAT ranges."""


def host_kind(url: str) -> HostKind:
    """Classify the host of ``url``.

    * ``loopback``: ``localhost``, 127.0.0.0/8, ::1.
    * ``private``: 10/8, 172.16/12, 192.168/16, fc00::/7 (RFC 1918 and ULA).
    * ``public``: any other address, link-local (169.254/16) included.
    * ``name``: any other hostname; it is not resolved.
    * ``invalid``: not an http(s) URL, or no host.
    """
    try:
        parts = urlsplit(url)
        host = parts.hostname
        parts.port  # noqa: B018 (raises ValueError on a malformed port)
    except ValueError:
        return "invalid"
    if parts.scheme not in _SCHEMES or not host:
        return "invalid"
    if host == "localhost":
        return "loopback"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return "name"
    return _address_kind(address)


def _address_kind(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> HostKind:
    if any(address in network for network in _LOOPBACK):
        return "loopback"
    if any(address in network for network in _PRIVATE):
        return "private"
    return "public"
