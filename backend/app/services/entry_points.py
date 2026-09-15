"""Entry-pool DNS/TCP probes (always against a literal IP), health state, and retention cleanup."""

from __future__ import annotations

import logging
import socket
import time
from datetime import datetime, timedelta, timezone
from threading import Lock

from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal
from app.models import EntryPoint, EntryPoolConfig, EntryProbeLog
from app.services.probe_address import ProbeAddressError, resolve_probe_ip

logger = logging.getLogger(__name__)
_probe_job_lock = Lock()


def add_log(
    db: Session,
    entry_id: int | None,
    event: str,
    level: str,
    summary: str,
) -> EntryProbeLog:
    row = EntryProbeLog(
        entry_id=entry_id,
        event=event,
        level=level,
        summary=summary[:2000],
    )
    db.add(row)
    return row


def probe_target(
    host: str,
    port: int,
    timeout: float | None = None,
    *,
    refused_is_reachable: bool = False,
) -> dict:
    """Resolve via public DNS and TCP-probe the literal IP. No database writes here.

    ``refused_is_reachable`` is for UDP entries (hysteria2/tuic): a TCP reset proves
    the IP answers, so only a timeout or other network error is unreachable.
    """
    timeout = timeout or float(get_settings().ip_probe_timeout_seconds)
    checked_at = datetime.now(timezone.utc)
    try:
        ip, dns_summary = resolve_probe_ip(host)
    except ProbeAddressError as exc:
        return {
            "reachable": False,
            "host": host,
            "port": int(port),
            "latency_ms": None,
            "checked_at": checked_at,
            "dns_ok": False,
            "dns_summary": f"DNS 解析失败: {host}: {exc}",
            "message": f"{host}:{port} 无法解析",
        }
    dns_summary = dns_summary or f"{host} 是 IP，直接探测"
    label = ip if ip == str(host).strip() else f"{host}({ip})"

    started = time.perf_counter()
    try:
        with socket.create_connection((ip, int(port)), timeout=timeout):
            latency = round((time.perf_counter() - started) * 1000, 1)
        return {
            "reachable": True,
            "host": host,
            "port": int(port),
            "latency_ms": latency,
            "checked_at": checked_at,
            "dns_ok": True,
            "dns_summary": dns_summary,
            "message": f"TCP {label}:{port} 可达（{latency}ms）",
        }
    except ConnectionRefusedError as exc:
        if refused_is_reachable:
            latency = round((time.perf_counter() - started) * 1000, 1)
            return {
                "reachable": True,
                "refused": True,
                "host": host,
                "port": int(port),
                "latency_ms": latency,
                "checked_at": checked_at,
                "dns_ok": True,
                "dns_summary": dns_summary,
                "message": f"TCP {label}:{port} 被拒绝，UDP 入口按 IP 可达处理（{latency}ms）",
            }
        return {
            "reachable": False,
            "host": host,
            "port": int(port),
            "latency_ms": None,
            "checked_at": checked_at,
            "dns_ok": True,
            "dns_summary": dns_summary,
            "message": f"TCP {label}:{port} 不可达: {exc}",
        }
    except OSError as exc:
        return {
            "reachable": False,
            "host": host,
            "port": int(port),
            "latency_ms": None,
            "checked_at": checked_at,
            "dns_ok": True,
            "dns_summary": dns_summary,
            "message": f"TCP {label}:{port} 不可达: {exc}",
        }


def probe_entry(db: Session, entry: EntryPoint) -> dict:
    result = probe_target(
        entry.host,
        entry.probe_port or entry.service_port,
        refused_is_reachable=getattr(entry, "transport", "tcp") == "udp",
    )
    add_log(
        db,
        entry.id,
        "dns_resolve",
        "info" if result["dns_ok"] else "error",
        result["dns_summary"],
    )
    add_log(
        db,
        entry.id,
        "tcping",
        "info" if result["reachable"] else "warn",
        result["message"],
    )
    entry.status = "healthy" if result["reachable"] else "unhealthy"
    entry.last_probe_at = result["checked_at"]
    db.add(entry)
    return result


def probe_all_entries() -> None:
    if not _probe_job_lock.acquire(blocking=False):
        return
    db = SessionLocal()
    try:
        for entry in db.query(EntryPoint).all():
            try:
                probe_entry(db, entry)
                db.commit()
            except Exception:  # noqa: BLE001
                logger.exception("入口探活异常 entry=%s", entry.id)
                db.rollback()
    finally:
        db.close()
        _probe_job_lock.release()


def cleanup_entry_logs() -> int:
    db = SessionLocal()
    try:
        config = db.query(EntryPoolConfig).filter(EntryPoolConfig.id == 1).first()
        retention = max(
            1,
            int(
                config.log_retention_hours
                if config
                else (get_settings().entry_log_retention_hours or 72)
            ),
        )
        cutoff = datetime.now(timezone.utc) - timedelta(hours=retention)
        deleted = (
            db.query(EntryProbeLog)
            .filter(EntryProbeLog.created_at < cutoff)
            .delete(synchronize_session=False)
        )
        db.commit()
        if deleted:
            logger.info("已清理 %s 条过期入口探活日志", deleted)
        return int(deleted)
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.exception("清理入口探活日志失败")
        return 0
    finally:
        db.close()
