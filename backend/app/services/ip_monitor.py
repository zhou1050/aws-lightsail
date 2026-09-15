"""TCP reachability monitor with conservative, rollback-capable static IP rotation.

Every probe connects to a literal IP (domains go through public DNS first): only
IP traffic egresses directly from mainland China on this host.
"""

from __future__ import annotations

import logging
import socket
import time
from datetime import datetime, timedelta, timezone
from threading import Lock

from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal
from app.models import AwsCredential, EntryPoint, InstanceSetting, OperationLog, User
from app.services import dnsmgr, instance_cache, node_endpoint, notifications
from app.services import lightsail as ls
from app.services import xiaov2board
from app.services.entry_points import add_log as add_entry_log
from app.services.operation_locks import instance_operation_lock
from app.services.probe_address import ProbeAddressError, resolve_probe_ip
from app.services.traffic import get_credential_keys

logger = logging.getLogger(__name__)
_job_lock = Lock()
# UDP/QUIC listeners have no TCP service. A TCP connect or reset still proves the
# IP answers from mainland China, so for these only a timeout means the IP is blocked.
_UDP_PROTOCOLS = frozenset({"hysteria2", "tuic"})


def probe_tcp(
    host: str,
    port: int,
    timeout: float | None = None,
    *,
    refused_is_reachable: bool = False,
) -> dict:
    """TCP-probe the IP behind ``host``.

    Domains are resolved through public DNS first (see probe_address). A DNS
    failure is ``inconclusive`` and must never count as a blocked entry. With
    ``refused_is_reachable`` (UDP protocols), a TCP reset proves the IP answers,
    so only a timeout or other network error means the IP is unreachable.
    """
    timeout = timeout or float(get_settings().ip_probe_timeout_seconds)
    try:
        ip, _dns_summary = resolve_probe_ip(host)
    except ProbeAddressError as exc:
        return {
            "reachable": False,
            "inconclusive": True,
            "host": host,
            "port": int(port),
            "latency_ms": None,
            "message": f"{host} 公共 DNS 解析失败，本轮不计入探测失败: {exc}",
        }
    label = ip if ip == str(host).strip() else f"{host}({ip})"
    started = time.perf_counter()
    try:
        with socket.create_connection((ip, int(port)), timeout=timeout):
            latency = round((time.perf_counter() - started) * 1000, 1)
            return {
                "reachable": True,
                "host": host,
                "ip": ip,
                "port": int(port),
                "latency_ms": latency,
                "message": f"TCP {label}:{port} 可达（{latency}ms）",
            }
    except ConnectionRefusedError as exc:
        if refused_is_reachable:
            latency = round((time.perf_counter() - started) * 1000, 1)
            return {
                "reachable": True,
                "refused": True,
                "host": host,
                "ip": ip,
                "port": int(port),
                "latency_ms": latency,
                "message": f"TCP {label}:{port} 被拒绝，UDP 协议按 IP 可达处理（{latency}ms）",
            }
        return {
            "reachable": False,
            "host": host,
            "ip": ip,
            "port": int(port),
            "latency_ms": None,
            "message": f"TCP {label}:{port} 不可达: {exc}",
        }
    except OSError as exc:
        return {
            "reachable": False,
            "host": host,
            "ip": ip,
            "port": int(port),
            "latency_ms": None,
            "message": f"TCP {label}:{port} 不可达: {exc}",
        }


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _daily_change_count(db: Session, setting: InstanceSetting, now: datetime) -> int:
    return (
        db.query(OperationLog)
        .filter(
            OperationLog.user_id == setting.user_id,
            OperationLog.action == "auto_change_ip",
            OperationLog.region == setting.region,
            OperationLog.target == setting.instance_name,
            OperationLog.status == "success",
            OperationLog.created_at >= now - timedelta(days=1),
        )
        .count()
    )


def _daily_entry_failover_count(db: Session, setting: InstanceSetting, now: datetime) -> int:
    return (
        db.query(OperationLog)
        .filter(
            OperationLog.user_id == setting.user_id,
            OperationLog.action == "entry_failover",
            OperationLog.region == setting.region,
            OperationLog.target == setting.instance_name,
            OperationLog.status == "success",
            OperationLog.created_at >= now - timedelta(days=1),
        )
        .count()
    )


def _log_result(
    db: Session,
    setting: InstanceSetting,
    status: str,
    message: str,
) -> None:
    db.add(
        OperationLog(
            user_id=setting.user_id,
            action="auto_change_ip",
            region=setting.region,
            target=setting.instance_name,
            status=status,
            message=message,
        )
    )


def _rotate_with_rollback(
    db: Session,
    setting: InstanceSetting,
    user: User,
    cred: AwsCredential,
    ak: str,
    sk: str,
    old_ip: str,
    old_panel_host: str | None = None,
    old_panel_port: int | None = None,
    dns_entry: EntryPoint | None = None,
    *,
    refused_is_reachable: bool = False,
    endpoint_plan: node_endpoint.EndpointPlan | None = None,
) -> bool:
    if setting.credential_id is None:
        setting.monitor_status = "external_alert"
        setting.monitor_message = "外部节点不允许执行 AWS 自动换 IP"
        return False
    lock = instance_operation_lock(user.id, cred.id, setting.region, setting.instance_name)
    if not lock.acquire(blocking=False):
        setting.monitor_status = "busy"
        setting.monitor_message = "实例正在执行其他操作，本轮跳过自动换 IP"
        return False

    result: dict = {}
    panel_updated = False
    dns_updated = False
    old_dns_value: str | None = None
    dns_managed = bool(
        dns_entry and getattr(dns_entry, "management_mode", "direct") == "dns"
    )
    try:
        if dns_managed:
            if not getattr(dns_entry, "dnsmgr_domain_id", None) or not getattr(
                dns_entry, "dnsmgr_record_id", None
            ):
                raise RuntimeError("DNS 托管入口缺少 dnsmgr 域名或记录绑定")
            if not dnsmgr.is_configured():
                raise RuntimeError("dnsmgr 尚未启用或配置不完整")
        result = ls.change_static_ip(
            ak,
            sk,
            setting.region,
            setting.instance_name,
            release_old=False,
        )
        new_ip = result.get("new_ip")
        old_sip = result.get("old_static_ip_name")
        new_sip = result.get("static_ip_name")
        if not new_ip or not old_sip or not new_sip:
            raise RuntimeError("AWS 未返回完整的新旧静态 IP 信息")

        # 新地址先通过连续 TCP 验证，再修改面板，避免把坏地址同步给用户。
        verification_port = (
            int(dns_entry.probe_port or dns_entry.service_port)
            if dns_managed
            else int(setting.monitor_port)
        )
        check = probe_tcp(
            new_ip, verification_port, refused_is_reachable=refused_is_reachable
        )
        if not check["reachable"]:
            time.sleep(3)
            check = probe_tcp(
                new_ip, verification_port, refused_is_reachable=refused_is_reachable
            )
        if not check["reachable"]:
            raise RuntimeError(f"新 IP 连通性验证失败: {check['message']}")

        if dns_managed:
            dns_result = dnsmgr.update_record(
                int(dns_entry.dnsmgr_domain_id),
                str(dns_entry.dnsmgr_record_id),
                new_ip,
            )
            old_dns_value = dns_result.get("old_value") or old_ip
            dns_updated = True
            # DNS needs TTL propagation; the next monitor round is the only health confirmer.
            dns_entry.status = "propagating"
            add_entry_log(
                db,
                dns_entry.id,
                "dns_update",
                "warn",
                f"DNS 记录已更新为 {new_ip}，等待 TTL 生效并由下一轮探测确认",
            )
        elif endpoint_plan is not None:
            # Domain hosts move only their A record; IP hosts are rewritten on the panel.
            node_endpoint.apply_ip_change(
                endpoint_plan,
                new_ip,
                port=old_panel_port if endpoint_plan.mode == "panel" else None,
            )
            panel_updated = True
        elif setting.xiaov2board_node_id is not None:
            if not setting.xiaov2board_node_type:
                raise RuntimeError("已绑定 Xiaov2board 节点 ID，但未选择节点类型")
            xiaov2board.sync_node_ip(
                setting.xiaov2board_node_type,
                setting.xiaov2board_node_id,
                new_ip,
                old_panel_port,
            )
            panel_updated = True

        release_warning = ""
        try:
            ls.release_static_ip(ak, sk, setting.region, old_sip)
        except ls.LightsailError as exc:
            release_warning = f"；旧静态 IP 待人工释放: {exc.message}"

        now = datetime.now(timezone.utc)
        endpoint_dns = endpoint_plan is not None and endpoint_plan.mode == "dns"
        setting.monitor_status = "dns_propagating" if dns_managed or endpoint_dns else "healthy"
        setting.monitor_failures = 0
        setting.monitor_last_change_at = now
        if old_panel_host and not dns_managed:
            setting.active_entry_id = None
        if dns_managed:
            setting.monitor_message = (
                f"自动换 IP 并更新 DNS 成功: {old_ip} -> {new_ip}；"
                f"等待 TTL 生效，下一轮探测确认{release_warning}"
            )
        elif endpoint_dns:
            setting.monitor_message = (
                f"自动换 IP 成功: {old_ip} -> {new_ip}；已把 {endpoint_plan.host} 的 A 记录改到新 IP，"
                f"面板地址保持域名，等待 TTL 生效{release_warning}"
            )
        else:
            setting.monitor_message = f"自动换 IP 成功: {old_ip} -> {new_ip}{release_warning}"
        _log_result(db, setting, "success", setting.monitor_message)
        instance_cache.invalidate((user.id, cred.id))
        logger.warning(
            "自动换 IP 成功 user=%s cred=#%s %s/%s %s -> %s",
            user.username,
            cred.id,
            setting.region,
            setting.instance_name,
            old_ip,
            new_ip,
        )
        notifications.send_notification(
            "auto_change_ip",
            "Lightsail 自动换 IP 成功",
            setting.monitor_message,
            {
                "region": setting.region,
                "name": setting.instance_name,
                "old_ip": old_ip,
                "new_ip": new_ip,
            },
        )
        return True
    except Exception as exc:  # noqa: BLE001
        old_sip = result.get("old_static_ip_name")
        new_sip = result.get("static_ip_name")
        if dns_updated and dns_entry and old_dns_value:
            try:
                dnsmgr.update_record(
                    int(dns_entry.dnsmgr_domain_id),
                    str(dns_entry.dnsmgr_record_id),
                    old_dns_value,
                )
            except Exception:  # noqa: BLE001
                logger.exception("回滚 dnsmgr DNS 记录失败")
                add_entry_log(
                    db,
                    dns_entry.id,
                    "dns_rollback",
                    "error",
                    "AWS 换 IP 失败后的 DNS 记录回滚失败，需要人工检查",
                )
        if old_sip and new_sip:
            ls.restore_static_ip_change(
                ak,
                sk,
                setting.region,
                setting.instance_name,
                old_sip,
                new_sip,
            )
        if panel_updated and endpoint_plan is not None:
            try:
                node_endpoint.rollback_ip_change(
                    endpoint_plan,
                    old_panel_host or old_ip,
                    port=old_panel_port if endpoint_plan.mode == "panel" else None,
                )
            except Exception:  # noqa: BLE001
                logger.exception("回滚节点地址（面板或 DNS）失败")
        elif panel_updated and setting.xiaov2board_node_id and setting.xiaov2board_node_type:
            try:
                xiaov2board.sync_node_ip(
                    setting.xiaov2board_node_type,
                    setting.xiaov2board_node_id,
                    old_panel_host or old_ip,
                    old_panel_port,
                )
            except Exception:  # noqa: BLE001
                logger.exception("回滚 Xiaov2board 节点 IP 失败")
        setting.monitor_status = "error"
        setting.monitor_message = f"自动换 IP 失败，已尝试回滚: {exc}"
        _log_result(db, setting, "error", setting.monitor_message)
        logger.exception(
            "自动换 IP 失败 user=%s cred=#%s %s/%s",
            user.username,
            cred.id,
            setting.region,
            setting.instance_name,
        )
        notifications.send_notification(
            "auto_change_ip_failed",
            "Lightsail 自动换 IP 失败",
            setting.monitor_message,
            {"region": setting.region, "name": setting.instance_name},
        )
        return False
    finally:
        lock.release()


def _try_entry_failover(
    db: Session,
    setting: InstanceSetting,
    current_entry: EntryPoint,
    now: datetime,
    *,
    allow_aws_fallback: bool = True,
    refused_is_reachable: bool = False,
) -> bool:
    last_change = _aware(getattr(setting, "entry_last_failover_at", None))
    cooldown_minutes = max(
        1, int(getattr(setting, "entry_failover_cooldown_minutes", 10) or 10)
    )
    if last_change and now - last_change < timedelta(minutes=cooldown_minutes):
        setting.monitor_status = "entry_cooldown"
        setting.monitor_message = f"入口切换仍在 {cooldown_minutes} 分钟冷却期"
        return False
    daily_limit = max(
        1, int(getattr(setting, "entry_failover_max_changes_per_day", 12) or 12)
    )
    if _daily_entry_failover_count(db, setting, now) >= daily_limit:
        setting.monitor_status = "entry_cooldown"
        setting.monitor_message = f"24 小时入口切换已达到 {daily_limit} 次上限"
        return False

    candidates = (
        db.query(EntryPoint)
        .filter(
            EntryPoint.user_id == setting.user_id,
            EntryPoint.id != current_entry.id,
            EntryPoint.status == "healthy",
        )
        .order_by(EntryPoint.last_probe_at.desc(), EntryPoint.id.asc())
        .all()
    )
    had_reachable_candidate = False
    for candidate in candidates:
        check = probe_tcp(
            candidate.host,
            candidate.probe_port or candidate.service_port,
            refused_is_reachable=refused_is_reachable,
        )
        if check.get("inconclusive"):
            add_entry_log(db, candidate.id, "dns_resolve", "warn", check["message"])
            continue
        candidate.last_probe_at = now
        candidate.status = "healthy" if check["reachable"] else "unhealthy"
        add_entry_log(
            db,
            candidate.id,
            "tcping",
            "info" if check["reachable"] else "warn",
            check["message"],
        )
        if not check["reachable"]:
            continue
        had_reachable_candidate = True
        try:
            xiaov2board.sync_node_ip(
                setting.xiaov2board_node_type,
                setting.xiaov2board_node_id,
                candidate.host,
                candidate.service_port,
            )
        except Exception as exc:  # noqa: BLE001
            add_entry_log(
                db,
                candidate.id,
                "failover",
                "error",
                f"同步面板失败，未切换入口: {exc}",
            )
            continue

        setting.active_entry_id = candidate.id
        setting.entry_last_failover_at = now
        setting.monitor_status = "healthy"
        setting.monitor_failures = 0
        setting.monitor_message = (
            f"入口秒切成功: {current_entry.name} -> {candidate.name} "
            f"({candidate.host}:{candidate.service_port})"
        )
        add_entry_log(db, current_entry.id, "failover", "warn", setting.monitor_message)
        # 单独 action 计数，绝不占用 AWS auto_change_ip 的每日次数。
        db.add(
            OperationLog(
                user_id=setting.user_id,
                action="entry_failover",
                region=setting.region,
                target=setting.instance_name,
                status="success",
                message=setting.monitor_message,
            )
        )
        notifications.send_notification(
            "entry_failover",
            "入口自动切换成功",
            setting.monitor_message,
            {"region": setting.region, "name": setting.instance_name},
        )
        return True

    if had_reachable_candidate:
        # A usable pool member exists, so an AWS rotation would violate the pool-first
        # contract and would likely fail at the same panel-sync step after spending an IP.
        setting.monitor_status = "error"
        setting.monitor_message = (
            "健康备用入口可达，但面板同步失败；"
            + (
                "本轮不触发 AWS 静态 IP 更换"
                if allow_aws_fallback
                else "外部节点不会执行 AWS 换 IP"
            )
        )
        add_entry_log(
            db,
            current_entry.id,
            "failover",
            "error",
            setting.monitor_message,
        )
        return False

    add_entry_log(
        db,
        current_entry.id,
        "all_unavailable",
        "error",
        (
            f"{setting.region}/{setting.instance_name} 没有可达的健康备用入口，"
            + (
                "将检查 AWS 换 IP 条件"
                if allow_aws_fallback
                else "外部节点只告警，不执行 AWS 换 IP"
            )
        ),
    )
    return False


def _check_one_impl(
    db: Session,
    setting: InstanceSetting,
    panel_nodes: list[dict],
) -> None:
    now = datetime.now(timezone.utc)
    previous_status = setting.monitor_status
    setting.monitor_last_checked_at = now
    is_external = setting.credential_id is None
    user = db.query(User).filter(User.id == setting.user_id).first()
    if not user:
        setting.monitor_status = "error"
        setting.monitor_message = (
            "用户不存在" if is_external else "用户或 AWS 凭证不存在"
        )
        return
    cred = None
    ak = sk = None
    instance = None
    if is_external:
        public_ip = str(getattr(setting, "external_host", "") or "").strip()
        if not public_ip:
            setting.monitor_status = "error"
            setting.monitor_message = "外部节点没有探测地址"
            return
    else:
        cred = (
            db.query(AwsCredential)
            .filter(
                AwsCredential.id == setting.credential_id,
                AwsCredential.user_id == setting.user_id,
            )
            .first()
        )
        if not cred:
            setting.monitor_status = "error"
            setting.monitor_message = "用户或 AWS 凭证不存在"
            return
        try:
            ak, sk = get_credential_keys(cred)
            instance = ls.get_instance(ak, sk, setting.region, setting.instance_name)
        except Exception as exc:  # noqa: BLE001
            setting.monitor_status = "error"
            setting.monitor_message = f"读取 AWS 实例状态失败: {exc}"
            return

        if (instance.get("state") or "").lower() != "running":
            setting.monitor_status = "paused"
            setting.monitor_failures = 0
            setting.monitor_message = f"实例状态为 {instance.get('state') or 'unknown'}，暂停探测"
            return
        public_ip = instance.get("public_ip")
        if not public_ip:
            setting.monitor_status = "error"
            setting.monitor_message = "实例没有公网 IP"
            return

    node_protocol = None
    if setting.xiaov2board_node_id and setting.xiaov2board_node_type:
        try:
            node_protocol = xiaov2board.get_node_protocol_from_nodes(
                panel_nodes,
                setting.xiaov2board_node_type,
                setting.xiaov2board_node_id,
            )
        except Exception:  # noqa: BLE001
            node_protocol = None
    udp_node = node_protocol in _UDP_PROTOCOLS

    active_entry = None
    if getattr(setting, "active_entry_id", None):
        active_entry = (
            db.query(EntryPoint)
            .filter(
                EntryPoint.id == setting.active_entry_id,
                EntryPoint.user_id == setting.user_id,
            )
            .first()
        )
        if active_entry is None:
            setting.active_entry_id = None
    probe_host = active_entry.host if active_entry else public_ip
    probe_port = (
        int(active_entry.probe_port or active_entry.service_port)
        if active_entry
        else int(setting.monitor_port)
    )
    result = probe_tcp(probe_host, probe_port, refused_is_reachable=udp_node)
    if result.get("inconclusive"):
        # A public DNS hiccup says nothing about blocking; never count it as a failure.
        if active_entry:
            add_entry_log(db, active_entry.id, "dns_resolve", "warn", result["message"])
        setting.monitor_status = "probe_unknown"
        setting.monitor_message = result["message"]
        return
    if active_entry:
        active_entry.last_probe_at = now
        active_entry.status = "healthy" if result["reachable"] else "unhealthy"
        add_entry_log(
            db,
            active_entry.id,
            "tcping",
            "info" if result["reachable"] else "warn",
            result["message"],
        )
    if result["reachable"]:
        if setting.xiaov2board_node_id and setting.xiaov2board_node_type:
            try:
                node_status = xiaov2board.get_node_status_from_nodes(
                    panel_nodes,
                    setting.xiaov2board_node_type,
                    setting.xiaov2board_node_id,
                )
            except Exception as exc:  # noqa: BLE001
                setting.monitor_status = "panel_unknown"
                setting.monitor_failures = 0
                setting.monitor_message = f"TCP 可达，但无法读取面板节点心跳: {exc}"
                return
            if not node_status["online"]:
                setting.monitor_status = "panel_down"
                setting.monitor_failures = 0
                setting.monitor_message = "TCP 可达，但面板节点心跳离线；不会自动换 IP"
                if previous_status != "panel_down":
                    notifications.send_notification(
                        "node_down",
                        "Xiaov2board 节点心跳离线",
                        f"{setting.region}/{setting.instance_name}: {setting.monitor_message}",
                        {
                            "region": setting.region,
                            "name": setting.instance_name,
                            "node_type": setting.xiaov2board_node_type,
                            "node_id": setting.xiaov2board_node_id,
                        },
                    )
                return
        setting.monitor_status = "healthy"
        setting.monitor_failures = 0
        setting.monitor_message = result["message"]
        return

    setting.monitor_failures = int(setting.monitor_failures or 0) + 1
    threshold = max(2, int(setting.monitor_failure_threshold or 3))
    setting.monitor_status = "blocked" if setting.monitor_failures >= threshold else "suspect"
    setting.monitor_message = (
        f"{result['message']}；连续失败 {setting.monitor_failures}/{threshold}"
    )
    if setting.monitor_failures < threshold:
        return
    if not setting.xiaov2board_node_id or not setting.xiaov2board_node_type:
        setting.monitor_status = "needs_confirmation"
        setting.monitor_message = "TCP 已连续失败，但没有面板节点心跳作为第二路信号"
        return
    try:
        node_status = xiaov2board.get_node_status_from_nodes(
            panel_nodes,
            setting.xiaov2board_node_type,
            setting.xiaov2board_node_id,
        )
    except Exception as exc:  # noqa: BLE001
        setting.monitor_status = "needs_confirmation"
        setting.monitor_message = f"TCP 已连续失败，但无法读取面板节点心跳: {exc}"
        return
    if not node_status["online"]:
        setting.monitor_status = "service_down"
        setting.monitor_message = (
            f"TCP 探测与面板心跳均失败，判断服务故障；只告警不换入口/IP "
            f"({setting.monitor_failures}/{threshold})"
        )
        if previous_status != "service_down":
            notifications.send_notification(
                "node_down",
                "Xiaov2board 节点服务异常",
                f"{setting.region}/{setting.instance_name}: {setting.monitor_message}",
                {
                    "region": setting.region,
                    "name": setting.instance_name,
                    "node_type": setting.xiaov2board_node_type,
                    "node_id": setting.xiaov2board_node_id,
                },
            )
        return

    # 故意保持非对称：入站 TCP 不通但节点仍能向面板心跳，才是单向封锁信号。
    setting.monitor_status = "signal_mismatch"
    setting.monitor_message = (
        f"{node_protocol} 为 UDP 协议，TCP 连续超时但面板心跳在线，判断 IP 可能被封"
        if udp_node
        else "TCP 连续失败但面板心跳在线，判断入口可能被单向封锁"
    )
    if is_external:
        dns_managed = bool(
            active_entry
            and getattr(active_entry, "management_mode", "direct") == "dns"
        )
        if (
            active_entry
            and not dns_managed
            and _try_entry_failover(
                db,
                setting,
                active_entry,
                now,
                allow_aws_fallback=False,
                refused_is_reachable=udp_node,
            )
        ):
            return
        if (
            active_entry
            and not dns_managed
            and setting.monitor_status in {"entry_cooldown", "error"}
        ):
            return
        setting.monitor_status = "external_alert"
        setting.monitor_message = (
            "外部节点 TCP 连续失败但面板心跳在线；只告警"
            "并保留入口池切换能力，不执行 AWS 换 IP"
        )
        if previous_status != "external_alert":
            notifications.send_notification(
                "external_node_unreachable",
                "外部节点入口疑似不可达",
                f"{setting.region}/{setting.instance_name}: {setting.monitor_message}",
                {
                    "region": setting.region,
                    "name": setting.instance_name,
                    "external_host": public_ip,
                },
            )
        return
    if not setting.auto_change_ip:
        return

    dns_managed = bool(
        active_entry
        and getattr(active_entry, "management_mode", "direct") == "dns"
    )
    if (
        active_entry
        and not dns_managed
        and _try_entry_failover(
            db, setting, active_entry, now, refused_is_reachable=udp_node
        )
    ):
        return
    if (
        active_entry
        and not dns_managed
        and setting.monitor_status in {"entry_cooldown", "error"}
    ):
        return
    if not instance.get("is_static_ip") or not instance.get("static_ip_name"):
        setting.monitor_status = "error"
        setting.monitor_message = "自动换 IP 要求实例已绑定静态 IP"
        return

    last_change = _aware(setting.monitor_last_change_at)
    cooldown = timedelta(minutes=max(30, int(setting.monitor_cooldown_minutes or 360)))
    if last_change and now - last_change < cooldown:
        setting.monitor_status = "cooldown"
        setting.monitor_message = "仍在自动换 IP 冷却期，本轮只记录失败"
        return
    max_per_day = max(1, int(get_settings().ip_monitor_max_changes_per_day or 1))
    if _daily_change_count(db, setting, now) >= max_per_day:
        setting.monitor_status = "cooldown"
        setting.monitor_message = f"24 小时自动换 IP 已达到 {max_per_day} 次上限"
        return
    endpoint_plan = None
    if not dns_managed:
        # Plan before touching AWS: a domain host that dnsmgr cannot move safely must
        # stop the rotation instead of being overwritten with a raw IP.
        try:
            endpoint_plan = node_endpoint.plan_ip_change(
                setting.xiaov2board_node_type, setting.xiaov2board_node_id, public_ip
            )
        except Exception as exc:  # noqa: BLE001
            setting.monitor_status = "needs_confirmation"
            setting.monitor_message = f"TCP 连续失败但面板心跳在线，未自动换 IP：{exc}"
            if previous_status != "needs_confirmation":
                notifications.send_notification(
                    "auto_change_ip_blocked",
                    "自动换 IP 已暂停，需要人工处理",
                    f"{setting.region}/{setting.instance_name}: {setting.monitor_message}",
                    {
                        "region": setting.region,
                        "name": setting.instance_name,
                        "node_type": setting.xiaov2board_node_type,
                        "node_id": setting.xiaov2board_node_id,
                    },
                )
            return
    _rotate_with_rollback(
        db,
        setting,
        user,
        cred,
        ak,
        sk,
        public_ip,
        active_entry.host if active_entry and not dns_managed else None,
        active_entry.service_port if active_entry and not dns_managed else None,
        dns_entry=active_entry if dns_managed else None,
        refused_is_reachable=udp_node,
        endpoint_plan=endpoint_plan,
    )


def _check_one(
    db: Session,
    setting: InstanceSetting,
    panel_nodes: list[dict],
) -> None:
    previous_status = setting.monitor_status
    _check_one_impl(db, setting, panel_nodes)
    current_status = setting.monitor_status
    if current_status == previous_status:
        return
    failures = int(setting.monitor_failures or 0)
    probe_message = setting.monitor_message or "本轮无探测消息"
    db.add(
        OperationLog(
            user_id=setting.user_id,
            action="monitor_status_change",
            region=setting.region,
            target=setting.instance_name,
            status=current_status,
            message=(
                f"{previous_status or 'unknown'} → {current_status}；"
                f"连续失败 {failures}；{probe_message}"
            ),
        )
    )


def check_all_monitors() -> None:
    if not _job_lock.acquire(blocking=False):
        logger.info("IP 探测任务仍在运行，本轮跳过")
        return
    db = SessionLocal()
    try:
        settings = db.query(InstanceSetting).filter(InstanceSetting.monitor_enabled.is_(True)).all()
        panel_nodes: list[dict] = []
        if any(
            setting.xiaov2board_node_id and setting.xiaov2board_node_type
            for setting in settings
        ):
            try:
                panel_nodes = xiaov2board.list_nodes()
            except Exception as exc:  # noqa: BLE001
                # 这是整轮面板快照失败，不代表任何单个节点异常；保持所有实例原状态。
                logger.warning(
                    "读取 Xiaov2board 节点快照失败，整轮跳过全部监控判断并保持原状态: %s",
                    exc,
                )
                return
        for setting in settings:
            try:
                _check_one(db, setting, panel_nodes)
                db.add(setting)
                db.commit()
            except Exception:  # noqa: BLE001
                logger.exception("IP 探测异常 %s/%s", setting.region, setting.instance_name)
                db.rollback()
    finally:
        db.close()
        _job_lock.release()
