"""Resolve probe targets to literal IPs before any TCP probe.

The control plane runs inside mainland China with domain-based split routing:
literal IPs egress directly, while domains resolve to fake-ip addresses and go
through a proxy. Probing a domain would therefore measure the proxy path and
report a blocked node as reachable, so every probe connects to an IP obtained
from public DNS instead of the system resolver.
"""

from __future__ import annotations

import ipaddress

from app.services import sni_library


class ProbeAddressError(RuntimeError):
    pass


def resolve_probe_ip(host: str) -> tuple[str, str | None]:
    """Return ``(ip, dns_summary)``; ``dns_summary`` is None for a literal IP."""
    target = str(host or "").strip()
    if not target:
        raise ProbeAddressError("探测地址为空")
    try:
        return str(ipaddress.ip_address(target.strip("[]"))), None
    except ValueError:
        pass
    try:
        addresses = sni_library.resolve_public_addresses(target.rstrip("."))
    except sni_library.SniLibraryError as exc:
        raise ProbeAddressError(str(exc)) from exc
    ipv4 = [item for item in addresses if ipaddress.ip_address(item).version == 4]
    chosen = (ipv4 or addresses)[0]
    return chosen, f"公共 DNS {target} -> {', '.join(addresses[:4])}"
