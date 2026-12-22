"""定时流量采集 + 可选超限自动关机。"""

from __future__ import annotations

import logging
import boto3
from datetime import datetime, timedelta, timezone
from threading import Lock
from concurrent.futures import ThreadPoolExecutor

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal
from app.models import AwsCredential, InstanceSetting, OperationLog, User
from app.services import lightsail as ls
from app.services import notifications, daily_traffic, known_ips
from app.services.consistency import run_consistency_check
from app.services.ip_monitor import check_all_monitors
from app.services.sni_library import recheck_all_sni_entries
from app.services.traffic import (
    bytes_to_gb,
    current_year_month,
    effective_auto_stop,
    effective_limit_gb,
    get_credential_keys,
    get_setting,
    month_start_utc,
    upsert_traffic,
)

logger = logging.getLogger(__name__)

_scheduler: BackgroundScheduler | None = None
_sync_lock = Lock()


class SyncInProgressError(RuntimeError):
    pass


def _maybe_send_traffic_warning(
    db: Session,
    user: User,
    cred: AwsCredential,
    setting: InstanceSetting | None,
    region: str,
    name: str,
    year_month: str,
    used_gb: float,
    limit_gb: float | None,
    auto_stop: bool,
) -> InstanceSetting | None:
    if limit_gb is None:
        return setting

    if limit_gb > 0:
        percent = round(used_gb / limit_gb * 100, 2)
    else:
        percent = 100.0 if used_gb > 0 else 0.0
    alert_level = 95 if percent >= 95 else 80 if percent >= 80 else 0

    if setting is None:
        if alert_level == 0:
            return None
        setting = InstanceSetting(
            user_id=user.id,
            credential_id=cred.id,
            region=region,
            instance_name=name,
            auto_stop_on_limit=auto_stop,
        )
        db.add(setting)

    if setting.traffic_alert_year_month != year_month:
        setting.traffic_alert_year_month = year_month
        setting.traffic_alert_level = 0

    if alert_level <= (setting.traffic_alert_level or 0):
        return setting

    sent = notifications.send_notification(
        "traffic_warning",
        f"Lightsail 流量使用预警（{alert_level}%）",
        (
            f"{region}/{name}: 已使用 {used_gb:.2f} GB / {limit_gb:.2f} GB "
            f"（{percent:.2f}%），自动关机{'已开启' if auto_stop else '未开启'}"
        ),
        {
            "region": region,
            "name": name,
            "used_gb": used_gb,
            "limit_gb": limit_gb,
            "percent": percent,
            "auto_stop": auto_stop,
        },
    )
    if sent:
        setting.traffic_alert_level = alert_level
        db.add(setting)
    return setting


def _fetch_instance_traffic(ak: str, sk: str, region: str, name: str, start: datetime, now: datetime) -> tuple:
    session = boto3.Session(aws_access_key_id=ak, aws_secret_access_key=sk, region_name=region)
    client = session.client("lightsail", config=ls.AWS_CLIENT_CONFIG)
    inn = ls.get_metric_sum_bytes(ak, sk, region, name, "NetworkIn", start, now, 86400, client=client)
    out = ls.get_metric_sum_bytes(ak, sk, region, name, "NetworkOut", start, now, 86400, client=client)
    days = None
    try:
        points = ls.get_metric_series(ak, sk, region, name, daily_traffic.daily_start(now) - timedelta(days=6), now, 3600, client=client)
        days = daily_traffic.group_days(points, now)
    except ls.LightsailError:
        logger.warning("每日流量读取失败 %s/%s，保留原日统计", region, name)
    return inn, out, days


def _sync_credential(db: Session, user: User, cred: AwsCredential) -> int:
    try:
        ak, sk = get_credential_keys(cred)
    except Exception as exc:  # noqa: BLE001
        logger.warning("用户 %s 凭证 #%s 解密失败: %s", user.username, cred.id, exc)
        return 0

    try:
        regions = ls.get_regions(ak, sk)
    except ls.LightsailError as exc:
        logger.warning(
            "用户 %s 凭证 #%s 获取区域失败: %s", user.username, cred.id, exc.message
        )
        return 0

    now = datetime.now(timezone.utc)
    start = month_start_utc(now)
    ym = current_year_month(now)
    count = 0

    # Bounded regional discovery, then one shared metric pool across regions.
    # Finish all network work before any database write can hold a SQLite lock.
    discovered = []
    with ThreadPoolExecutor(max_workers=5, thread_name_prefix="traffic-read") as pool:
        scans = [(r["name"], pool.submit(ls.list_instances_in_region, ak, sk, r["name"])) for r in regions]
        for region, future in scans:
            try:
                discovered.append((region, future.result()))
            except ls.LightsailError as exc:
                logger.warning("用户 %s 凭证 #%s 区域 %s 列实例失败: %s",
                               user.username, cred.id, region, exc.message)
        metrics = {
            (region, inst["name"]): pool.submit(_fetch_instance_traffic, ak, sk, region, inst["name"], start, now)
            for region, instances in discovered for inst in instances if inst.get("name")
        }
    for region, instances in discovered:
        for inst in instances:
            name = inst.get("name")
            if not name:
                continue
            try:
                # Do not acquire a write lock before the potentially slow AWS metric requests.
                known_ips.remember(db, user.id, cred.id, inst)
                inn, out, days = metrics[(region, name)].result()
                if days:
                    daily_traffic.upsert_days(db, user.id, cred.id, region, name, days, now)
                upsert_traffic(db, user.id, cred.id, region, name, ym, inn, out)
                count += 1

                # 可选：超限且勾选了 auto_stop 才关机
                setting = get_setting(db, user.id, region, name, cred.id)
                limit = effective_limit_gb(user, setting)
                auto_stop = effective_auto_stop(user, setting)
                total_gb = bytes_to_gb((inn or 0) + (out or 0))
                setting = _maybe_send_traffic_warning(
                    db,
                    user,
                    cred,
                    setting,
                    region,
                    name,
                    ym,
                    total_gb,
                    limit,
                    auto_stop,
                )
                state = (inst.get("state") or "").lower()
                if (
                    auto_stop
                    and limit is not None
                    and total_gb > limit
                    and state == "running"
                ):
                    try:
                        ls.stop_instance(ak, sk, region, name)
                        db.add(
                            OperationLog(
                                user_id=user.id,
                                action="auto_stop_on_limit",
                                region=region,
                                target=name,
                                status="success",
                                message=(
                                    f"超限自动关机: {total_gb}GB > {limit}GB "
                                    f"(credential=#{cred.id})"
                                ),
                            )
                        )
                        logger.warning(
                            "超限自动关机 user=%s %s/%s %.2fGB > %.2fGB",
                            user.username,
                            region,
                            name,
                            total_gb,
                            limit,
                        )
                        notifications.send_notification(
                            "auto_stop",
                            "Lightsail 流量超限自动关机",
                            f"{region}/{name}: {total_gb} GB > {limit} GB",
                            {
                                "region": region,
                                "name": name,
                                "total_gb": total_gb,
                                "limit_gb": limit,
                            },
                        )
                    except ls.LightsailError as exc:
                        db.add(
                            OperationLog(
                                user_id=user.id,
                                action="auto_stop_on_limit",
                                region=region,
                                target=name,
                                status="error",
                                message=exc.message,
                            )
                        )
                        logger.warning(
                            "超限自动关机失败 user=%s %s/%s: %s",
                            user.username,
                            region,
                            name,
                            exc.message,
                        )
                db.commit()
            except ls.LightsailError as exc:
                db.rollback()
                logger.warning(
                    "采集流量失败 user=%s cred=#%s %s/%s: %s",
                    user.username,
                    cred.id,
                    region,
                    name,
                    exc.message,
                )
    return count


def _sync_user_traffic_unlocked(db: Session, user: User) -> int:
    if not user.credentials:
        return 0
    total = 0
    for cred in list(user.credentials):
        total += _sync_credential(db, user, cred)
    if total:
        db.commit()
    return total


def sync_user_traffic(db: Session, user: User) -> int:
    """同步用户流量；避免与定时任务或另一手动同步同时写 SQLite。"""
    if not _sync_lock.acquire(blocking=False):
        raise SyncInProgressError("流量同步正在进行，请稍后再试")
    try:
        return _sync_user_traffic_unlocked(db, user)
    finally:
        _sync_lock.release()


def sync_all_users() -> None:
    if not _sync_lock.acquire(blocking=False):
        logger.info("已有流量同步任务运行，本次定时任务跳过")
        return
    try:
        db = SessionLocal()
        try:
            # 有任意凭证的用户
            user_ids = [r[0] for r in db.query(AwsCredential.user_id).distinct().all()]
            users = db.query(User).filter(User.id.in_(user_ids)).all() if user_ids else []
            total = 0
            for user in users:
                try:
                    # 确保加载 credentials
                    _ = list(user.credentials)
                    total += _sync_user_traffic_unlocked(db, user)
                except Exception:  # noqa: BLE001
                    logger.exception("采集用户 %s 流量异常", user.username)
                    db.rollback()
            logger.info("流量采集完成，写入 %s 条记录", total)
        finally:
            db.close()
    finally:
        _sync_lock.release()


def cleanup_operation_logs(now: datetime | None = None) -> int:
    """Delete operation history older than the configured retention period."""
    retention_days = max(1, int(get_settings().operation_log_retention_days or 90))
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=retention_days)
    db = SessionLocal()
    try:
        deleted = (
            db.query(OperationLog)
            .filter(OperationLog.created_at < cutoff)
            .delete(synchronize_session=False)
        )
        db.commit()
        return int(deleted or 0)
    finally:
        db.close()


def start_scheduler() -> BackgroundScheduler:
    global _scheduler
    if _scheduler is not None:
        return _scheduler
    settings = get_settings()
    scheduler = BackgroundScheduler(timezone="UTC")
    scheduler.add_job(
        sync_all_users,
        "interval",
        minutes=max(5, int(settings.collect_interval_minutes or 5)),
        id="traffic_collector",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        check_all_monitors,
        "interval",
        minutes=max(1, int(settings.ip_monitor_interval_minutes or 2)),
        id="ip_monitor",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        cleanup_operation_logs,
        "interval",
        hours=24,
        id="operation_log_cleanup",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        recheck_all_sni_entries,
        "interval",
        hours=24,
        id="sni_library_recheck",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        run_consistency_check,
        "interval",
        hours=1,
        id="consistency_audit",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    from app.routers.server_ops import run_scheduled
    scheduler.add_job(run_scheduled, "interval", minutes=5, id="server_diagnostics",
                      max_instances=1, coalesce=True)
    scheduler.start()
    _scheduler = scheduler
    logger.info(
        "调度已启动：流量 %s 分钟，IP 探测 %s 分钟",
        settings.collect_interval_minutes,
        settings.ip_monitor_interval_minutes,
    )
    return scheduler


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None


def collection_status() -> dict:
    job = _scheduler.get_job("traffic_collector") if _scheduler else None
    return {
        "collect_interval_minutes": max(5, get_settings().collect_interval_minutes),
        "next_collect_at": getattr(job, "next_run_time", None),
        "collection_in_progress": _sync_lock.locked(),
    }
