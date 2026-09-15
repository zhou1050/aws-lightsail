"""Move a bound node's client-facing address to a new instance IP.

A node whose panel host is an IP gets that host rewritten. A node whose host is a
domain keeps the domain forever: real certificates (HTTP-01/DNS-01) and client
subscriptions depend on it, so only its dnsmgr A record moves. Every domain change
is planned before any AWS mutation, so an unmanaged or unexpected record stops the
IP change instead of being discovered half-way through it.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import Any, Literal

from app.services import dnsmgr, xiaov2board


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


def plan_ip_change(node_type: str, node_id: int, old_ip: str | None) -> EndpointPlan:
    """Decide how an IP change reaches clients; raise before AWS is touched if it cannot."""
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
    if not records:
        raise NodeEndpointError(f"{guard}：dnsmgr 中没有 {host} 的 A 记录")
    if len(records) > 1:
        raise NodeEndpointError(f"{guard}：{host} 存在多条 A 记录，无法安全选择")
    current = dnsmgr.record_value_text(records[0]).strip()
    if old_ip and current != old_ip:
        raise NodeEndpointError(
            f"{guard}：A 记录当前指向 {current or '空'}，不是本机 IP {old_ip}"
        )
    record_id = records[0].get("RecordId")
    if record_id in {None, ""}:
        raise NodeEndpointError(f"{guard}：dnsmgr 解析记录缺少 RecordId")
    return EndpointPlan(
        node_type,
        int(node_id),
        host,
        "dns",
        domain_id=int(binding["domain_id"]),
        record_id=str(record_id),
        old_ip=old_ip,
    )


def apply_ip_change(
    plan: EndpointPlan, new_ip: str, *, port: int | str | None = None
) -> dict[str, Any]:
    if plan.mode == "dns":
        result = dnsmgr.update_record(int(plan.domain_id), str(plan.record_id), new_ip)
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
        dnsmgr.update_record(
            int(plan.domain_id), str(plan.record_id), plan.old_ip or previous_address
        )
        return
    if port is None:
        xiaov2board.sync_node_ip(plan.node_type, plan.node_id, previous_address)
    else:
        xiaov2board.sync_node_ip(plan.node_type, plan.node_id, previous_address, port)
