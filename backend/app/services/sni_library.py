"""User-maintained REALITY SNI validation, allocation and periodic rechecks."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
import ssl
import subprocess
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urljoin, urlsplit

from sqlalchemy.orm import Session

import httpx

from app.config import get_settings
from app.database import SessionLocal
from app.models import OperationLog, SniEntry
from app.services import notifications, xiaov2board

logger = logging.getLogger(__name__)

_DOMAIN_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_RECHECK_MIN_AGE = timedelta(hours=20)


class SniLibraryError(RuntimeError):
    pass


class SniBindingConflict(SniLibraryError):
    pass


def normalize_domain(value: str) -> str:
    raw = str(value or "").strip().rstrip(".")
    if not raw or "://" in raw or any(char in raw for char in "/?#@:"):
        raise SniLibraryError("请输入纯域名，不要包含协议、端口或路径")
    try:
        domain = raw.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise SniLibraryError("域名格式无效") from exc
    labels = domain.split(".")
    if len(domain) > 253 or len(labels) < 2 or any(
        not _DOMAIN_LABEL.fullmatch(label) for label in labels
    ):
        raise SniLibraryError("域名格式无效")
    try:
        ipaddress.ip_address(domain)
    except ValueError:
        return domain
    raise SniLibraryError("SNI 必须是域名，不能是 IP 地址")


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _query_public_dns(domain: str, resolver_url: str, timeout: float) -> list[str]:
    addresses: list[str] = []
    errors: list[str] = []
    with httpx.Client(timeout=timeout) as client:
        for record_type in ("A", "AAAA"):
            try:
                response = client.get(
                    resolver_url,
                    params={"name": domain, "type": record_type},
                    headers={"accept": "application/dns-json"},
                )
                response.raise_for_status()
                payload = response.json()
                if int(payload.get("Status", -1)) != 0:
                    errors.append(f"{record_type} 状态码 {payload.get('Status')}")
                    continue
                for answer in payload.get("Answer") or []:
                    if answer.get("type") not in {1, 28}:
                        continue
                    candidate = str(answer.get("data") or "").strip()
                    try:
                        ipaddress.ip_address(candidate)
                    except ValueError:
                        continue
                    addresses.append(candidate)
            except (httpx.HTTPError, ValueError, TypeError) as exc:
                errors.append(f"{record_type}: {exc}")
    if not addresses and errors:
        raise SniLibraryError(f"公共 DNS 解析失败: {'; '.join(errors)}")
    return list(dict.fromkeys(addresses))


def _resolve_public_addresses(domain: str, timeout: float = 10.0) -> list[str]:
    resolver_url = get_settings().sni_dns_resolver_url.strip()
    if not resolver_url:
        raise SniLibraryError("未配置公共 DNS 解析器地址")
    addresses = _query_public_dns(domain, resolver_url, timeout)
    if not addresses:
        raise SniLibraryError("公共 DNS 未返回 A/AAAA 地址")
    rejected = [
        address
        for address in addresses
        if not ipaddress.ip_address(address).is_global
    ]
    if rejected:
        raise SniLibraryError(
            f"公共 DNS 解析到非公网地址，拒绝探测: {', '.join(rejected)}"
        )
    return addresses


def resolve_public_addresses(domain: str, timeout: float = 10.0) -> list[str]:
    """Resolve through the configured public DoH resolver, bypassing the system resolver."""
    return _resolve_public_addresses(domain, timeout)


def _connect_tls(
    domain: str,
    address: str,
    timeout: float,
    alpn_protocols: list[str],
) -> ssl.SSLSocket:
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.set_alpn_protocols(alpn_protocols)
    raw = socket.create_connection((address, 443), timeout=timeout)
    try:
        return context.wrap_socket(raw, server_hostname=domain)
    except Exception:
        raw.close()
        raise


def _tls_probe(domain: str, address: str, timeout: float) -> dict[str, Any]:
    started = time.perf_counter()
    with _connect_tls(domain, address, timeout, ["h2", "http/1.1"]) as connection:
        latency_ms = round((time.perf_counter() - started) * 1000, 1)
        certificate = connection.getpeercert()
        not_after = certificate.get("notAfter")
        expires_at = (
            datetime.fromtimestamp(ssl.cert_time_to_seconds(not_after), timezone.utc)
            if not_after
            else None
        )
        return {
            "tls_version": connection.version(),
            "alpn": connection.selected_alpn_protocol(),
            "latency_ms": latency_ms,
            "cert_expires_at": expires_at,
        }


def _redirects_to_other_domain(
    domain: str, address: str, timeout: float
) -> bool:
    with _connect_tls(domain, address, timeout, ["http/1.1"]) as connection:
        request = (
            f"GET / HTTP/1.1\r\nHost: {domain}\r\n"
            "User-Agent: NodeKeeper-SNI-Check/1.0\r\n"
            "Connection: close\r\n\r\n"
        )
        connection.sendall(request.encode("ascii"))
        response = b""
        while b"\r\n\r\n" not in response and len(response) < 65536:
            chunk = connection.recv(4096)
            if not chunk:
                break
            response += chunk
    header_text = response.split(b"\r\n\r\n", 1)[0].decode("iso-8859-1")
    lines = header_text.split("\r\n")
    if not lines:
        raise SniLibraryError("目标站未返回 HTTP 响应")
    parts = lines[0].split()
    if len(parts) < 2 or not parts[1].isdigit():
        raise SniLibraryError("目标站返回了无效 HTTP 状态行")
    if int(parts[1]) not in {301, 302}:
        return False
    headers = {}
    for line in lines[1:]:
        if ":" in line:
            key, value = line.split(":", 1)
            headers[key.strip().lower()] = value.strip()
    location = headers.get("location")
    if not location:
        return False
    target_host = urlsplit(urljoin(f"https://{domain}/", location)).hostname
    return bool(target_host and normalize_domain(target_host) != domain)


def _has_ocsp_stapling(domain: str, address: str, timeout: float) -> bool:
    connect_address = f"[{address}]:443" if ":" in address else f"{address}:443"
    try:
        result = subprocess.run(
            [
                "openssl",
                "s_client",
                "-connect",
                connect_address,
                "-servername",
                domain,
                "-status",
                "-alpn",
                "h2",
            ],
            input="",
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SniLibraryError(f"OCSP 检查失败: {exc}") from exc
    output = f"{result.stdout}\n{result.stderr}"
    return "OCSP Response Status: successful" in output


def _verify_certificate_chain(
    domain: str, address: str, timeout: float
) -> tuple[bool, str | None]:
    """Check whether the presented chain verifies against a public trust store.

    A REALITY dest must look exactly like a real, publicly trusted site under
    active probing; a self-signed or otherwise untrusted chain gives it away.
    ``_tls_probe`` already validates the chain as a side effect of connecting,
    but on failure that only surfaces as an opaque exception string, so this
    runs the check separately with openssl to get a labelled, stable reason.
    """
    connect_address = f"[{address}]:443" if ":" in address else f"{address}:443"
    try:
        result = subprocess.run(
            [
                "openssl",
                "s_client",
                "-connect",
                connect_address,
                "-servername",
                domain,
                "-verify",
                "5",
            ],
            input="",
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SniLibraryError(f"证书链检查失败: {exc}") from exc
    output = f"{result.stdout}\n{result.stderr}"
    match = re.search(r"Verify return code:\s*(\d+)\s*\(([^)]*)\)", output)
    if not match:
        raise SniLibraryError("证书链检查失败: 未能解析 openssl 输出")
    code, reason = match.group(1), match.group(2)
    return (code == "0", None if code == "0" else reason)


def check_domain(domain: str, timeout: float = 10.0) -> dict[str, Any]:
    normalized = normalize_domain(domain)
    checked_at = datetime.now(timezone.utc)
    result: dict[str, Any] = {
        "tls13_ok": None,
        "http2_ok": None,
        "is_redirect": None,
        "ocsp_stapling": None,
        "reachable_from_host": None,
        "chain_valid": None,
        "chain_issue": None,
        "latency_ms": None,
        "cert_expires_at": None,
        "last_checked_at": checked_at,
        "error": None,
    }
    try:
        addresses = _resolve_public_addresses(normalized, timeout)
        tls_result = _tls_probe(normalized, addresses[0], timeout)
        redirect = _redirects_to_other_domain(normalized, addresses[0], timeout)
        ocsp_stapling = _has_ocsp_stapling(normalized, addresses[0], timeout)
        chain_valid, chain_issue = _verify_certificate_chain(
            normalized, addresses[0], timeout
        )
        result.update(
            {
                "tls13_ok": tls_result["tls_version"] == "TLSv1.3",
                "http2_ok": tls_result["alpn"] == "h2",
                "is_redirect": redirect,
                "ocsp_stapling": ocsp_stapling,
                "reachable_from_host": True,
                "chain_valid": chain_valid,
                "chain_issue": chain_issue,
                "latency_ms": tls_result["latency_ms"],
                "cert_expires_at": tls_result["cert_expires_at"],
            }
        )
    except Exception as exc:  # noqa: BLE001
        for field in (
            "tls13_ok",
            "http2_ok",
            "is_redirect",
            "ocsp_stapling",
            "reachable_from_host",
            "chain_valid",
            "chain_issue",
            "latency_ms",
            "cert_expires_at",
        ):
            result[field] = None
        result["error"] = str(exc)
    return result


def automatic_checks_ok(value: Any, now: datetime | None = None) -> bool | None:
    expires_at = _aware(
        value.get("cert_expires_at")
        if isinstance(value, dict)
        else getattr(value, "cert_expires_at", None)
    )

    def field(name: str) -> Any:
        return value.get(name) if isinstance(value, dict) else getattr(value, name, None)

    if (
        field("reachable_from_host") is False
        or field("tls13_ok") is False
        or field("http2_ok") is False
        or field("is_redirect") is True
        or field("chain_valid") is False
        or (expires_at is not None and expires_at <= (now or datetime.now(timezone.utc)))
    ):
        return False
    if (
        field("reachable_from_host") is None
        or field("tls13_ok") is None
        or field("http2_ok") is None
        or field("is_redirect") is None
        or field("chain_valid") is None
        or expires_at is None
    ):
        return None
    return True


def is_qualified(entry: SniEntry, now: datetime | None = None) -> bool:
    return automatic_checks_ok(entry, now) is True and entry.cn_reachable is True


def qualification_status(entry: SniEntry, now: datetime | None = None) -> str:
    if entry.last_checked_at is None:
        return "unverified"
    automatic_ok = automatic_checks_ok(entry, now)
    if automatic_ok is None:
        return "unverified"
    if automatic_ok is True and entry.cn_reachable is True:
        return "qualified"
    if automatic_ok is True and entry.cn_reachable is None:
        return "cn_unverified"
    return "unqualified"


def apply_check_result(entry: SniEntry, result: dict[str, Any]) -> None:
    for field in (
        "tls13_ok",
        "http2_ok",
        "is_redirect",
        "ocsp_stapling",
        "reachable_from_host",
        "chain_valid",
        "chain_issue",
        "latency_ms",
        "cert_expires_at",
        "last_checked_at",
    ):
        setattr(entry, field, result.get(field))
    entry.check_error = result.get("error")


def check_and_update_entry(entry: SniEntry) -> dict[str, Any]:
    result = check_domain(entry.domain)
    apply_check_result(entry, result)
    return result


def _check_entry_in_new_session(user_id: int, entry_id: int) -> None:
    db = SessionLocal()
    try:
        entry = (
            db.query(SniEntry)
            .filter(SniEntry.id == entry_id, SniEntry.user_id == user_id)
            .first()
        )
        if entry is None:
            return
        check_and_update_entry(entry)
        db.add(entry)
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("后台校验 SNI 失败 user=%s entry=%s", user_id, entry_id)
    finally:
        db.close()


async def check_entries_in_background(user_id: int, entry_ids: list[int]) -> None:
    """Check SNI entries off the event loop, with at most five concurrent probes."""
    semaphore = asyncio.Semaphore(5)

    async def check_one(entry_id: int) -> None:
        async with semaphore:
            await asyncio.to_thread(_check_entry_in_new_session, user_id, entry_id)

    await asyncio.gather(*(check_one(entry_id) for entry_id in entry_ids))


def bind_entry_to_node(
    db: Session,
    entry: SniEntry,
    node_type: str,
    node_id: int,
    *,
    takeover: bool = False,
) -> dict[str, Any]:
    if not is_qualified(entry):
        raise SniLibraryError("只有自动检测通过且已人工标记大陆可访问的 SNI 才能绑定")
    current_binding = (
        (entry.bound_node_type, entry.bound_node_id)
        if entry.bound_node_type and entry.bound_node_id
        else None
    )
    target = (node_type, int(node_id))
    if current_binding and current_binding != target and not takeover:
        raise SniBindingConflict(
            f"SNI 已绑定 {current_binding[0]}#{current_binding[1]}；勾选接管后才能改绑"
        )

    nodes = xiaov2board.list_nodes()
    node = next(
        (
            item
            for item in nodes
            if item.get("type") == node_type and int(item.get("id") or 0) == int(node_id)
        ),
        None,
    )
    if node is None:
        raise SniLibraryError(f"找不到 Xiaov2board 节点 {node_type}#{node_id}")
    if node_type != "v2node" or node.get("protocol") != "vless" or node.get("tls") not in {2, "2"}:
        raise SniLibraryError("SNI 库只能联动 vless + REALITY（tls=2）的 v2node 节点")
    tls_settings = node.get("tls_settings")
    if not isinstance(tls_settings, dict):
        raise SniLibraryError("目标 REALITY 节点缺少 tls_settings")

    old_for_target = (
        db.query(SniEntry)
        .filter(
            SniEntry.bound_node_type == node_type,
            SniEntry.bound_node_id == int(node_id),
            SniEntry.id != entry.id,
        )
        .first()
    )
    updated_tls_settings = {
        **tls_settings,
        "dest": entry.domain,
        "server_name": entry.domain,
    }
    try:
        xiaov2board.update_node(
            int(node_id), tls_settings=updated_tls_settings
        )
    except Exception as exc:  # noqa: BLE001
        raise SniLibraryError(f"更新面板节点 SNI 失败: {exc}") from exc

    if old_for_target is not None:
        old_for_target.bound_node_id = None
        old_for_target.bound_node_type = None
        db.add(old_for_target)
        # Release the unique node binding before assigning it to another row.
        # Keep both updates in the caller's transaction so rollback remains possible.
        db.flush()
    entry.bound_node_type = node_type
    entry.bound_node_id = int(node_id)
    db.add(entry)
    return {
        "bound": True,
        "node_type": node_type,
        "node_id": int(node_id),
        "taken_over_from": current_binding if current_binding != target else None,
        "released_sni_id": old_for_target.id if old_for_target is not None else None,
        "takeover": bool(current_binding and current_binding != target),
    }


def _release_entry(db: Session, entry: SniEntry, reason: str) -> dict[str, Any]:
    released = {
        "sni_id": entry.id,
        "domain": entry.domain,
        "node_type": entry.bound_node_type,
        "node_id": entry.bound_node_id,
        "reason": reason,
    }
    entry.bound_node_type = None
    entry.bound_node_id = None
    db.add(entry)
    db.add(
        OperationLog(
            user_id=entry.user_id,
            action="release_sni_binding",
            target=entry.domain,
            status="success",
            message=reason,
        )
    )
    return released


def release_bindings_for_node(
    db: Session, node_type: str, node_id: int, reason: str
) -> list[dict[str, Any]]:
    """Release local SNI bindings of one node. Never writes to the panel; caller commits."""
    entries = (
        db.query(SniEntry)
        .filter(
            SniEntry.bound_node_type == node_type,
            SniEntry.bound_node_id == int(node_id),
        )
        .all()
    )
    return [
        _release_entry(db, entry, f"自动释放：{node_type}#{node_id} {reason}")
        for entry in entries
    ]


def _stale_binding_reason(
    node_key: tuple[str, int], node: dict[str, Any] | None
) -> str | None:
    label = f"{node_key[0]}#{node_key[1]}"
    if node is None:
        return f"自动释放：{label} 已不存在"
    protocol = str(node.get("protocol") or "").strip().lower()
    try:
        tls = int(node.get("tls") or 0)
    except (TypeError, ValueError):
        tls = None
    if node_key[0] != "v2node" or protocol != "vless" or tls != 2:
        return (
            f"自动释放：{label} 当前为 {protocol or '未知协议'}/tls={node.get('tls')}，"
            "不再是 VLESS+REALITY"
        )
    return None


def release_stale_bindings(
    db: Session,
    panel_nodes: list[dict[str, Any]],
    *,
    only_node: tuple[str, int] | None = None,
) -> list[dict[str, Any]]:
    """Release bindings whose node is gone or no longer VLESS+REALITY.

    ``panel_nodes`` must be one complete, successfully fetched panel list. An
    empty list is treated as untrustworthy and releases nothing. A server_name
    drift is left to the consistency audit and never releases a binding.
    """
    if not panel_nodes:
        return []
    by_key: dict[tuple[str, int], dict[str, Any]] = {}
    for node in panel_nodes:
        try:
            by_key[(str(node.get("type")), int(node.get("id")))] = node
        except (TypeError, ValueError):
            continue
    query = db.query(SniEntry).filter(
        SniEntry.bound_node_type.isnot(None), SniEntry.bound_node_id.isnot(None)
    )
    if only_node is not None:
        query = query.filter(
            SniEntry.bound_node_type == only_node[0],
            SniEntry.bound_node_id == int(only_node[1]),
        )
    released: list[dict[str, Any]] = []
    for entry in query.all():
        node_key = (str(entry.bound_node_type), int(entry.bound_node_id))
        reason = _stale_binding_reason(node_key, by_key.get(node_key))
        if reason is not None:
            released.append(_release_entry(db, entry, reason))
    return released


def recheck_all_sni_entries(now: datetime | None = None) -> int:
    checked_now = now or datetime.now(timezone.utc)
    db = SessionLocal()
    checked = 0
    try:
        entries = db.query(SniEntry).all()
        for entry in entries:
            last_checked = _aware(entry.last_checked_at)
            if last_checked and checked_now - last_checked < _RECHECK_MIN_AGE:
                continue
            was_qualified = is_qualified(entry, last_checked or checked_now)
            result = check_domain(entry.domain)
            apply_check_result(entry, result)
            db.add(entry)
            checked += 1
            if was_qualified and qualification_status(entry, checked_now) == "unqualified":
                notifications.send_notification(
                    "sni_became_unqualified",
                    "SNI 已变为不合格",
                    f"{entry.domain} 的自动复检未通过，请检查后再用于 REALITY 节点",
                    {"sni_id": entry.id, "domain": entry.domain},
                )
        db.commit()
        return checked
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
