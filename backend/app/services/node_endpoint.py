"""Move a bound node's client-facing address to a new instance IP.

A node whose panel host is an IP gets that host rewritten. A node whose host is a
domain keeps the domain forever: real certificates (HTTP-01/DNS-01) and client
subscriptions depend on it, so only its dnsmgr A record moves. The address AWS
reports is authoritative, so the record is repointed at it regardless of what it
holds now; the record is created when missing. Only cases this code cannot act on
safely — a domain dnsmgr does not manage, or several A records for one name — stop
the IP change, and they are detected before any AWS mutation.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import Any, Literal

from app.services import dnsmgr, sni_library, xiaov2board


class NodeEndpointError(RuntimeError):
    pass


@dataclass(frozen=True)
class EndpointPlan:
    node_type: str
    node_id: int
    host: str
    mode: Literal["panel", "dns"]
    domain_id: int | None = None
    record_id: str | None = None
    old_ip: str | None = None


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value.strip("[]"))
    except ValueError:
        return False
    return True


def _public_ipv4(host: str) -> list[str]:
    """IPv4 answers from public DNS; an empty list means none (or unresolvable)."""
    try:
        addresses = sni_library.resolve_public_addresses(host)
    except sni_library.SniLibraryError:
        return []
    return [item for item in addresses if not _is_ipv6(item)]


def _is_ipv6(value: str) -> bool:
    return ipaddress.ip_address(value).version == 6


def plan_ip_change(node_type: str, node_id: int, old_ip: str | None) -> EndpointPlan:
    """Decide how an IP change reaches clients; raise before AWS is touched if it cannot.

    ``old_ip`` is only remembered for rollback; it is never used to veto the change.
    """
    label = f"{node_type}#{node_id}"
    node = next(
        (
            item
            for item in xiaov2board.list_nodes()
            if item.get("type") == node_type and int(item.get("id") or 0) == int(node_id)
        ),
        None,
    )
    if node is None:
        raise NodeEndpointError(f"找不到面板节点 {label}")
    host = str(node.get("host") or "").strip()
    if not host or _is_ip(host):
        return EndpointPlan(node_type, int(node_id), host, "panel")

    guard = f"节点 {label} 的地址是域名 {host}，为避免把域名改成 IP，本次不换 IP"
    if not dnsmgr.is_configured():
        raise NodeEndpointError(f"{guard}：dnsmgr 未启用或配置不完整")
    try:
        binding = dnsmgr.split_fqdn(host)
        records = dnsmgr.existing_a_records(host, binding)
    except dnsmgr.DnsmgrError as exc:
        raise NodeEndpointError(f"{guard}：{exc}") from exc
    if len(records) > 1:
        raise NodeEndpointError(f"{guard}：{host} 存在多条 A 记录，无法安全选择")
    if not records:
        # dnsmgr may be blind to a domain it nominally manages (e.g. a provider whose
        # record listing comes back empty). Creating a record then duplicates the
        # real one, so a public A record dnsmgr cannot see stops the change.
        public = _public_ipv4(host)
        if public:
            raise NodeEndpointError(
                f"{guard}：dnsmgr 读不到 {host} 的 A 记录，但公网 DNS 已解析到 "
                f"{', '.join(public)}，无法安全修改，避免新建重复记录"
            )
    record_id = records[0].get("RecordId") if records else None
    if records and record_id in {None, ""}:
        raise NodeEndpointError(f"{guard}：dnsmgr 解析记录缺少 RecordId")
    return EndpointPlan(
        node_type,
        int(node_id),
        host,
        "dns",
        domain_id=int(binding["domain_id"]),
        record_id=str(record_id) if record_id else None,
        old_ip=old_ip,
    )


def apply_ip_change(
    plan: EndpointPlan, new_ip: str, *, port: int | str | None = None
) -> dict[str, Any]:
    if plan.mode == "dns":
        # The AWS address wins: repoint whatever the record holds, or create it.
        if plan.record_id:
            result = dnsmgr.update_record(int(plan.domain_id), str(plan.record_id), new_ip)
        else:
            result = dnsmgr.ensure_record_points_to_ip(plan.host, new_ip)
        # Read back from dnsmgr, not public DNS: resolver caches keep the old answer for
        # a full TTL, so a public readback would fail (and roll back) a correct change.
        held = [
            dnsmgr.record_value_text(record)
            for record in dnsmgr.existing_a_records(plan.host)
        ]
        if not any(new_ip in value for value in held):
            raise NodeEndpointError(
                f"dnsmgr 已提交修改，但回读 {plan.host} 的 A 记录是 {held or '空'}，不是 {new_ip}"
            )
        return {**result, "mode": "dns", "host": plan.host}
    if port is None:
        result = xiaov2board.sync_node_ip(plan.node_type, plan.node_id, new_ip)
    else:
        result = xiaov2board.sync_node_ip(plan.node_type, plan.node_id, new_ip, port)
    return {**result, "mode": "panel"}


def rollback_ip_change(
    plan: EndpointPlan, previous_address: str, *, port: int | str | None = None
) -> None:
    if plan.mode == "dns":
        # Rolling back means the machine keeps its old address, so the record follows it.
        dnsmgr.ensure_record_points_to_ip(plan.host, plan.old_ip or previous_address)
        return
    if port is None:
        xiaov2board.sync_node_ip(plan.node_type, plan.node_id, previous_address)
    else:
        xiaov2board.sync_node_ip(plan.node_type, plan.node_id, previous_address, port)
