"""Read-only consistency audit across AWS, panel, DNS, bindings and the SNI library."""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock
from typing import Any, Callable

from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import (
    AwsCredential,
    ConsistencyIssue,
    EntryPoint,
    InstanceSetting,
    SniEntry,
    User,
    Xiaov2boardConfig,
)
from app.services import dnsmgr, lightsail as ls, notifications, sni_library, xiaov2board
from app.services.traffic import get_credential_keys

logger = logging.getLogger(__name__)

_run_lock = Lock()


@dataclass(frozen=True)
class ConsistencyFinding:
    user_id: int
    issue_key: str
    issue_type: str
    object_label: str
    expected_value: str
    actual_value: str
    region: str | None = None
    instance_name: str | None = None
    node_type: str | None = None
    node_id: int | None = None
    entry_id: int | None = None


def _normalized(value: Any) -> str:
    return str(value or "").strip().rstrip(".").lower()


def _node_key(node_type: Any, node_id: Any) -> tuple[str, int] | None:
    if not node_type or node_id in {None, ""}:
        return None
    try:
        return str(node_type), int(node_id)
    except (TypeError, ValueError):
        return None


def _node_tags(node: dict[str, Any]) -> set[str]:
    tags = node.get("tags")
    if isinstance(tags, str):
        return {
            item.strip().lower()
            for item in tags.replace("，", ",").split(",")
            if item.strip()
        }
    elif isinstance(tags, list):
        return {str(item).strip().lower() for item in tags if str(item).strip()}
    return set()


def _is_template_node(node: dict[str, Any]) -> bool:
    return "template" in _node_tags(node) and not bool(node.get("show", 0))


def orphan_exclude_tags(db: Session) -> set[str]:
    row = db.query(Xiaov2boardConfig).filter(Xiaov2boardConfig.id == 1).first()
    configured = getattr(row, "orphan_exclude_tags", "relay") if row else "relay"
    return {
        item.strip().lower()
        for item in str(configured or "").replace("，", ",").split(",")
        if item.strip()
    }


def _finding(
    setting: InstanceSetting,
    issue_type: str,
    suffix: str,
    label: str,
    expected: Any,
    actual: Any,
    *,
    node_type: str | None = None,
    node_id: int | None = None,
    entry_id: int | None = None,
) -> ConsistencyFinding:
    return ConsistencyFinding(
        user_id=setting.user_id,
        issue_key=f"{issue_type}:setting:{setting.id}:{suffix}",
        issue_type=issue_type,
        region=setting.region,
        instance_name=setting.instance_name,
        node_type=node_type,
        node_id=node_id,
        entry_id=entry_id,
        object_label=label,
        expected_value=str(expected),
        actual_value=str(actual),
    )


def collect_findings(
    db: Session,
    panel_nodes: list[dict[str, Any]],
    *,
    dns_resolver: Callable[[int, str | int], dict[str, Any]] = dnsmgr.resolve_binding,
    excluded_orphan_tags: set[str] | None = None,
) -> tuple[list[ConsistencyFinding], set[str]]:
    """Build findings without mutating panel, DNS, AWS or local binding records."""
    settings = db.query(InstanceSetting).all()
    entries = {row.id: row for row in db.query(EntryPoint).all()}
    sni_entries = db.query(SniEntry).all()
    credentials = {row.id: row for row in db.query(AwsCredential).all()}
    panel_by_key = {
        key: node
        for node in panel_nodes
        if (key := _node_key(node.get("type"), node.get("id"))) is not None
    }
    bound_keys = {
        key
        for setting in settings
        if (key := _node_key(
            setting.xiaov2board_node_type, setting.xiaov2board_node_id
        ))
        is not None
    }
    credential_keys: dict[int, tuple[str, str]] = {}
    findings: list[ConsistencyFinding] = []
    excluded_tags = {tag.lower() for tag in (excluded_orphan_tags or set())}
    complete_types = {
        "panel_host_mismatch",
        "panel_port_mismatch",
        "dns_target_mismatch",
        "panel_node_missing",
        "orphan_panel_node",
        "sni_server_name_mismatch",
    }

    def actual_address(setting: InstanceSetting) -> str | None:
        if setting.credential_id is None:
            return str(setting.external_host or "").strip() or None
        credential = credentials.get(setting.credential_id)
        if credential is None:
            logger.warning(
                "一致性巡检找不到凭证 setting=%s credential=%s",
                setting.id,
                setting.credential_id,
            )
            complete_types.discard("panel_host_mismatch")
            complete_types.discard("dns_target_mismatch")
            return None
        try:
            keys = credential_keys.get(credential.id)
            if keys is None:
                keys = get_credential_keys(credential)
                credential_keys[credential.id] = keys
            raw = ls.get_instance(
                keys[0], keys[1], setting.region, setting.instance_name
            )
            return str(raw.get("public_ip") or "").strip() or None
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "一致性巡检读取实例地址失败 %s/%s: %s",
                setting.region,
                setting.instance_name,
                exc,
            )
            complete_types.discard("panel_host_mismatch")
            complete_types.discard("dns_target_mismatch")
            return None

    for setting in settings:
        node_key = _node_key(
            setting.xiaov2board_node_type, setting.xiaov2board_node_id
        )
        entry = entries.get(setting.active_entry_id) if setting.active_entry_id else None
        needs_address = node_key is not None or (
            entry is not None and entry.management_mode == "dns"
        )
        address = actual_address(setting) if needs_address else None
        label = f"{setting.region}/{setting.instance_name}"

        if node_key is not None:
            node_type, node_id = node_key
            node = panel_by_key.get(node_key)
            node_label = f"{label} · {node_type}#{node_id}"
            if node is None:
                findings.append(
                    _finding(
                        setting,
                        "panel_node_missing",
                        f"{node_type}:{node_id}",
                        node_label,
                        f"面板存在 {node_type}#{node_id}",
                        "面板节点不存在",
                        node_type=node_type,
                        node_id=node_id,
                    )
                )
            else:
                if address is not None and _normalized(node.get("host")) != _normalized(address):
                    findings.append(
                        _finding(
                            setting,
                            "panel_host_mismatch",
                            f"{node_type}:{node_id}",
                            node_label,
                            address,
                            node.get("host") or "未设置",
                            node_type=node_type,
                            node_id=node_id,
                        )
                    )
                if entry is not None:
                    panel_ports = xiaov2board._port_intervals(node.get("port"))
                    port_matches = any(
                        start <= int(entry.service_port) <= end
                        for start, end in panel_ports
                    )
                    if not port_matches:
                        findings.append(
                            _finding(
                                setting,
                                "panel_port_mismatch",
                                f"{node_type}:{node_id}:entry:{entry.id}",
                                f"{node_label} · 入口 {entry.name}",
                                entry.service_port,
                                node.get("port") or "未设置",
                                node_type=node_type,
                                node_id=node_id,
                                entry_id=entry.id,
                            )
                        )

        if entry is not None and entry.management_mode == "dns" and address is not None:
            dns_label = f"{label} · DNS 入口 {entry.name}"
            if entry.dnsmgr_domain_id is None or not entry.dnsmgr_record_id:
                findings.append(
                    _finding(
                        setting,
                        "dns_target_mismatch",
                        f"entry:{entry.id}",
                        dns_label,
                        address,
                        "未绑定 dnsmgr 记录",
                        entry_id=entry.id,
                    )
                )
            else:
                try:
                    record = dns_resolver(
                        int(entry.dnsmgr_domain_id), entry.dnsmgr_record_id
                    )
                    record_value = record.get("record_value")
                    if isinstance(record_value, list):
                        record_value = ", ".join(str(item) for item in record_value)
                    if _normalized(record_value) != _normalized(address):
                        findings.append(
                            _finding(
                                setting,
                                "dns_target_mismatch",
                                f"entry:{entry.id}",
                                dns_label,
                                address,
                                record_value or "未设置",
                                entry_id=entry.id,
                            )
                        )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("一致性巡检读取 DNS 入口 %s 失败: %s", entry.id, exc)
                    complete_types.discard("dns_target_mismatch")

    admin = (
        db.query(User).filter(User.is_admin.is_(True)).order_by(User.id.asc()).first()
    )
    if admin is not None:
        for node_key, node in panel_by_key.items():
            if (
                node_key[0] != "v2node"
                or node_key in bound_keys
                or _is_template_node(node)
                or bool(_node_tags(node) & excluded_tags)
            ):
                continue
            node_type, node_id = node_key
            findings.append(
                ConsistencyFinding(
                    user_id=admin.id,
                    issue_key=f"orphan_panel_node:{node_type}:{node_id}",
                    issue_type="orphan_panel_node",
                    node_type=node_type,
                    node_id=node_id,
                    object_label=f"{node_type}#{node_id} · {node.get('name') or '未命名节点'}",
                    expected_value="存在 NodeKeeper 实例绑定",
                    actual_value="没有任何实例绑定",
                )
            )

    for entry in sni_entries:
        node_key = _node_key(entry.bound_node_type, entry.bound_node_id)
        if node_key is None:
            continue
        node = panel_by_key.get(node_key)
        tls_settings = node.get("tls_settings") if node is not None else None
        server_name = (
            tls_settings.get("server_name")
            if isinstance(tls_settings, dict)
            else None
        )
        if node is None or _normalized(server_name) != _normalized(entry.domain):
            findings.append(
                ConsistencyFinding(
                    user_id=entry.user_id,
                    issue_key=f"sni_server_name_mismatch:sni:{entry.id}:{node_key[0]}:{node_key[1]}",
                    issue_type="sni_server_name_mismatch",
                    node_type=node_key[0],
                    node_id=node_key[1],
                    object_label=f"SNI {entry.domain} · {node_key[0]}#{node_key[1]}",
                    expected_value=entry.domain,
                    actual_value=(
                        "面板节点不存在" if node is None else str(server_name or "未设置")
                    ),
                )
            )

    return findings, complete_types


def _notification_payload(finding: ConsistencyFinding) -> tuple[str, str, dict[str, Any]]:
    message = (
        f"{finding.object_label}: 期望 {finding.expected_value}，"
        f"实际 {finding.actual_value}"
    )
    details = {
        "issue_type": finding.issue_type,
        "region": finding.region,
        "instance_name": finding.instance_name,
        "node_type": finding.node_type,
        "node_id": finding.node_id,
        "entry_id": finding.entry_id,
        "expected_value": finding.expected_value,
        "actual_value": finding.actual_value,
    }
    return "NodeKeeper 配置一致性异常", message, details


def run_consistency_check(
    *,
    db: Session | None = None,
    panel_nodes: list[dict[str, Any]] | None = None,
    now: datetime | None = None,
    dns_resolver: Callable[[int, str | int], dict[str, Any]] = dnsmgr.resolve_binding,
) -> dict[str, Any]:
    """Run one audit. External integrations are read-only; stale local SNI bindings are released."""
    if not _run_lock.acquire(blocking=False):
        return {"skipped": True, "reason": "consistency check already running"}
    owns_db = db is None
    session = db or SessionLocal()
    checked_at = now or datetime.now(timezone.utc)
    pending_notifications: list[ConsistencyFinding] = []
    try:
        snapshot = panel_nodes if panel_nodes is not None else xiaov2board.list_nodes()
        # Local-only cleanup; panel, DNS and AWS stay read-only in this audit.
        sni_library.release_stale_bindings(session, snapshot)
        findings, complete_types = collect_findings(
            session,
            snapshot,
            dns_resolver=dns_resolver,
            excluded_orphan_tags=orphan_exclude_tags(session),
        )
        finding_by_key = {
            (finding.user_id, finding.issue_key): finding for finding in findings
        }
        existing = session.query(ConsistencyIssue).all()
        existing_by_key = {(row.user_id, row.issue_key): row for row in existing}

        for key, finding in finding_by_key.items():
            row = existing_by_key.get(key)
            if row is None:
                row = ConsistencyIssue(
                    user_id=finding.user_id,
                    issue_key=finding.issue_key,
                    issue_type=finding.issue_type,
                    first_detected_at=checked_at,
                    is_expected=False,
                )
                session.add(row)
                pending_notifications.append(finding)
            elif row.actual_value != finding.actual_value:
                row.is_expected = False
                row.expected_note = None
                row.expected_at = None
                pending_notifications.append(finding)

            row.issue_type = finding.issue_type
            row.region = finding.region
            row.instance_name = finding.instance_name
            row.node_type = finding.node_type
            row.node_id = finding.node_id
            row.entry_id = finding.entry_id
            row.object_label = finding.object_label
            row.expected_value = finding.expected_value
            row.actual_value = finding.actual_value
            row.last_confirmed_at = checked_at

        for row in existing:
            if (
                (row.user_id, row.issue_key) not in finding_by_key
                and row.issue_type in complete_types
            ):
                session.delete(row)

        session.commit()
        for finding in pending_notifications:
            title, message, details = _notification_payload(finding)
            notifications.send_notification(
                "consistency_issue", title, message, details
            )

        rows = session.query(ConsistencyIssue).all()
        by_type = dict(Counter(row.issue_type for row in rows))
        return {
            "skipped": False,
            "checked_at": checked_at,
            "total": len(rows),
            "unresolved": sum(not row.is_expected for row in rows),
            "notified": len(pending_notifications),
            "by_type": by_type,
        }
    except Exception:
        session.rollback()
        raise
    finally:
        if owns_db:
            session.close()
        _run_lock.release()
