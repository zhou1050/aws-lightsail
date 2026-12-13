from __future__ import annotations

import asyncio
import logging
import secrets
import string
from time import monotonic

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.config import get_settings
from app.deps import get_current_admin, get_current_user
from app.models import AwsCredential, InstanceSetting, OperationLog, User
from app.schemas import (
    BatchTrafficLimitsUpdate,
    BatchTrafficLimitsOut,
    ChangeIpResponse,
    CreateInstanceResponse,
    InstanceCreate,
    InstanceCredentialsOut,
    InstanceExecOut,
    InstanceExecRequest,
    InstancePasswordUpdate,
    InstancePasswordUpdateResult,
    InstancePasswordVerify,
    InstanceLoginTest,
    InstanceOut,
    InstanceReplaceRequest,
    InstanceResetRequest,
    InstanceSettingsUpdate,
    InstanceTraffic,
    IpChangePlanOut,
    OperationResult,
    ProbeResult,
)
from app.security import decrypt_secret, encrypt_secret
from app.services import lightsail as ls
from app.services import command_audit, known_ips, instance_cache, instance_maintenance, system_reset, login_checks
from app.services import node_endpoint, notifications, remote_exec, startup_script as startup_scripts, xiaov2board
from app.services.ip_monitor import probe_tcp, wait_until_reachable
from app.services.operation_locks import instance_operation_lock
from app.services.traffic import (
    NoCredentialsError,
    effective_auto_stop,
    effective_limit_gb,
    get_setting,
    get_user_aws_keys_and_cred,
    traffic_for_instance,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/instances", tags=["instances"])

_background_scans: set[asyncio.Task] = set()
_PASSWORD_SAFE_SYMBOLS = "-_.:@%+="


def _keys(user: User, credential_id: int | None = None):
    try:
        return get_user_aws_keys_and_cred(user, credential_id)
    except NoCredentialsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _external_setting_for_aws_route(
    db: Session,
    user_id: int,
    region: str,
    name: str,
    credential_id: int | None,
) -> InstanceSetting | None:
    if credential_id is not None:
        return None
    return (
        db.query(InstanceSetting)
        .filter(
            InstanceSetting.user_id == user_id,
            InstanceSetting.credential_id.is_(None),
            InstanceSetting.region == region,
            InstanceSetting.instance_name == name,
        )
        .first()
    )


def _reject_external_aws_operation(
    db: Session,
    user_id: int,
    region: str,
    name: str,
    credential_id: int | None,
    action: str,
) -> None:
    if _external_setting_for_aws_route(db, user_id, region, name, credential_id):
        raise HTTPException(
            status_code=400,
            detail=f"外部节点只支持监控和告警，不能执行 AWS {action}",
        )


def _generate_instance_password(length: int = 20) -> str:
    """Generate a shell-friendly password containing all required character classes."""
    if length < 4:
        raise ValueError("密码长度不能小于 4")
    alphabet = string.ascii_letters + string.digits + _PASSWORD_SAFE_SYMBOLS
    chars = [
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.digits),
        secrets.choice(_PASSWORD_SAFE_SYMBOLS),
    ]
    chars.extend(secrets.choice(alphabet) for _ in range(length - len(chars)))
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def _startup_script_fields(db: Session, setting: InstanceSetting | None) -> dict:
    """Output fields describing an instance's boot script and where it comes from."""
    if setting is None:
        return {}
    eff = startup_scripts.effective(db, setting)
    return {
        "startup_script": startup_scripts.read_script(setting),
        "startup_script_mode": setting.startup_script_mode,
        "startup_variables": startup_scripts.read_variables(setting) or None,
        "startup_script_pending": eff is not None
        and startup_scripts.effective_hash(eff) != setting.startup_script_applied_hash,
        "startup_script_source": eff.source if eff else None,
    }


async def _create_instance_resource(
    access_key: str,
    secret_key: str,
    *,
    region: str,
    instance_name: str,
    blueprint_id: str,
    bundle_id: str,
    availability_zone: str | None,
    allocate_static_ip: bool,
    root_password: str,
    platform: str | None,
    open_all_ports: bool,
    startup_script: str | None,
    startup_script_mode: str,
) -> dict:
    """Create the AWS instance using the shared password and a free-form boot script."""
    return await asyncio.to_thread(
        ls.create_instance,
        access_key,
        secret_key,
        region,
        instance_name,
        blueprint_id,
        bundle_id,
        availability_zone,
        allocate_static_ip,
        root_password,
        platform,
        open_all_ports,
        startup_script,
        startup_script_mode,
    )


async def _bind_node_to_new_instance(
    ak: str, sk: str, *, region: str, instance_name: str, node_type: str, node_id: int
) -> dict:
    """Point an existing panel node's endpoint at a freshly created instance."""
    raw = await asyncio.to_thread(ls.get_instance, ak, sk, region, instance_name)
    public_ip = raw.get("public_ip")
    if not public_ip:
        raise RuntimeError("AWS 尚未返回实例公网 IP")
    plan = await asyncio.to_thread(node_endpoint.plan_ip_change, node_type, node_id, None)
    await asyncio.to_thread(node_endpoint.apply_ip_change, plan, public_ip)
    return raw


def _build_replacement_setting(
    old_setting: InstanceSetting,
    *,
    user_id: int,
    credential_id: int,
    region: str,
    instance_name: str,
    node_id: int,
    root_password_enc: str,
    startup_applied_hash: str | None = None,
) -> InstanceSetting:
    """Copy persistent policy/monitor settings while keeping the new password distinct."""
    return InstanceSetting(
        user_id=user_id,
        credential_id=credential_id,
        region=region,
        instance_name=instance_name,
        monthly_limit_gb=old_setting.monthly_limit_gb,
        auto_stop_on_limit=old_setting.auto_stop_on_limit,
        root_password_enc=root_password_enc,
        note=old_setting.note,
        monitor_enabled=old_setting.monitor_enabled,
        monitor_port=old_setting.monitor_port,
        monitor_failure_threshold=old_setting.monitor_failure_threshold,
        monitor_cooldown_minutes=old_setting.monitor_cooldown_minutes,
        auto_change_ip=old_setting.auto_change_ip,
        monitor_status=("pending" if old_setting.monitor_enabled else "disabled"),
        monitor_failures=0,
        monitor_message=(
            "换机完成，等待下一轮探测" if old_setting.monitor_enabled else None
        ),
        xiaov2board_node_id=node_id,
        xiaov2board_node_type="v2node",
        startup_script=old_setting.startup_script,
        startup_script_mode=old_setting.startup_script_mode,
        startup_variables=old_setting.startup_variables,
        startup_script_applied_hash=startup_applied_hash,
    )


def _log(
    db: Session,
    user_id: int,
    action: str,
    region: str | None,
    target: str | None,
    status: str,
    message: str | None = None,
) -> None:
    db.add(
        OperationLog(
            user_id=user_id,
            action=action,
            region=region,
            target=target,
            status=status,
            message=message,
        )
    )


def _validate_unique_node_binding(
    db: Session,
    user_id: int,
    node_type: str | None,
    node_id: int | None,
    current_setting_id: int | None = None,
    takeover_bound_node: bool = False,
) -> InstanceSetting | None:
    if bool(node_type) != bool(node_id):
        raise HTTPException(status_code=400, detail="面板节点类型和节点 ID 必须同时设置")
    if not node_type or not node_id:
        return None
    query = db.query(InstanceSetting).filter(
        InstanceSetting.user_id == user_id,
        InstanceSetting.xiaov2board_node_type == node_type,
        InstanceSetting.xiaov2board_node_id == node_id,
    )
    if current_setting_id is not None:
        query = query.filter(InstanceSetting.id != current_setting_id)
    bound = query.first()
    if bound and not takeover_bound_node:
        raise HTTPException(
            status_code=409,
            detail=f"该面板节点已绑定实例 {bound.region}/{bound.instance_name}",
        )
    return bound


async def _node_uses_udp(node_type: str | None, node_id: int | None) -> bool:
    """UDP nodes treat a TCP reset as proof the IP answers; unknown protocols stay strict."""
    if not node_type or not node_id:
        return False
    try:
        panel_nodes = await asyncio.to_thread(xiaov2board.list_nodes)
        protocol = xiaov2board.get_node_protocol_from_nodes(panel_nodes, node_type, node_id)
    except Exception:  # noqa: BLE001
        return False
    return protocol in {"hysteria2", "tuic"}


def _to_out(
    db: Session,
    user: User,
    raw: dict,
    credential_id: int,
    account_label: str | None,
) -> InstanceOut:
    region = raw["region"]
    name = raw["name"]
    setting = get_setting(db, user.id, region, name, credential_id)
    traffic = traffic_for_instance(db, user, region, name, credential_id) or {}
    limit = effective_limit_gb(user, setting)
    if traffic.get("limit_gb") is None:
        traffic["limit_gb"] = limit
        traffic["over_limit"] = limit is not None and traffic.get("total_gb", 0) > limit
    return InstanceOut(
        name=name,
        region=region,
        availability_zone=raw.get("availability_zone"),
        state=raw.get("state") or "unknown",
        public_ip=raw.get("public_ip"),
        monthly_transfer_gb=raw.get("monthly_transfer_gb"),
        **known_ips.fields(db, user.id, credential_id, raw),
        private_ip=raw.get("private_ip"),
        blueprint_id=raw.get("blueprint_id"),
        blueprint_name=raw.get("blueprint_name"),
        bundle_id=raw.get("bundle_id"),
        is_static_ip=bool(raw.get("is_static_ip")),
        static_ip_name=raw.get("static_ip_name"),
        created_at=raw.get("created_at"),
        cpu_count=raw.get("cpu_count"),
        ram_size_gb=raw.get("ram_size_gb"),
        disks=raw.get("disks") or [],
        traffic=InstanceTraffic(**traffic) if traffic else None,
        monthly_limit_gb=setting.monthly_limit_gb if setting else None,
        auto_stop_on_limit=effective_auto_stop(user, setting),
        note=setting.note if setting else None,
        credential_id=credential_id,
        account_label=account_label,
        root_password_saved=bool(setting and getattr(setting, "root_password_enc", None)),
        **login_checks.fields(db, user.id, credential_id, raw, setting),
        monitor_enabled=bool(setting.monitor_enabled) if setting else False,
        monitor_port=int(setting.monitor_port or 443) if setting else 443,
        monitor_failure_threshold=int(setting.monitor_failure_threshold or 3) if setting else 3,
        monitor_cooldown_minutes=int(setting.monitor_cooldown_minutes or 360) if setting else 360,
        auto_change_ip=bool(setting.auto_change_ip) if setting else False,
        monitor_status=setting.monitor_status if setting else "disabled",
        monitor_failures=int(setting.monitor_failures or 0) if setting else 0,
        monitor_last_checked_at=setting.monitor_last_checked_at if setting else None,
        monitor_last_change_at=setting.monitor_last_change_at if setting else None,
        monitor_message=setting.monitor_message if setting else None,
        xiaov2board_node_id=setting.xiaov2board_node_id if setting else None,
        xiaov2board_node_type=setting.xiaov2board_node_type if setting else None,
        **_startup_script_fields(db, setting),
    )


async def _scan_credential_instances(
    key: instance_cache.CacheKey,
    credential_id: int,
    access_key: str,
    secret_key: str,
    semaphore: asyncio.Semaphore,
    cache_ttl: int,
    request_started: float,
    force: bool,
) -> tuple[instance_cache.InstanceSnapshot | None, list[str]]:
    errors: list[str] = []
    async with instance_cache.scan_lock(key):
        cached = instance_cache.get_snapshot(key)
        if instance_cache.is_fresh(cached, cache_ttl) and (
            not force or (cached and cached.refreshed_at >= request_started)
        ):
            return cached, []

        try:
            regions = await asyncio.to_thread(ls.get_regions, access_key, secret_key)
        except ls.LightsailError as exc:
            suffix = "（已返回缓存）" if cached else ""
            return cached, [f"凭证#{credential_id}: {exc.message}{suffix}"]
        except Exception as exc:  # noqa: BLE001
            suffix = "（已返回缓存）" if cached else ""
            return cached, [f"凭证#{credential_id}: {exc}{suffix}"]

        async def fetch_region(region_name: str) -> tuple[str, list[dict] | str]:
            async with semaphore:
                try:
                    items = await asyncio.to_thread(
                        ls.list_instances_in_region,
                        access_key,
                        secret_key,
                        region_name,
                    )
                    return region_name, items
                except ls.LightsailError as exc:
                    return region_name, exc.message

        results = await asyncio.gather(*[fetch_region(r["name"]) for r in regions])
        region_items: dict[str, list[dict]] = {}
        for region_name, payload in results:
            if isinstance(payload, str):
                errors.append(f"凭证#{credential_id}/{region_name}: {payload}")
                # A temporary regional failure must not make an existing server disappear.
                if cached and region_name in cached.regions:
                    region_items[region_name] = cached.regions[region_name]
                continue
            region_items[region_name] = payload
        return instance_cache.store_snapshot(key, region_items), errors


_address_saves: set[tuple[int, int]] = set()


async def _remember_addresses(user_id: int, credential_id: int, items: list[dict]) -> tuple[None, list[str]]:
    key = (user_id, credential_id)
    if key in _address_saves:
        return None, []
    _address_saves.add(key)
    try:
        await asyncio.to_thread(known_ips.persist_observations, user_id, credential_id, items)
    finally:
        _address_saves.discard(key)
    return None, []


def _track_background_scan(task: asyncio.Task) -> None:
    _background_scans.add(task)

    def completed(done: asyncio.Task) -> None:
        _background_scans.discard(done)
        if done.cancelled():
            return
        try:
            _snapshot, errors = done.result()
            if errors:
                logger.warning("后台实例扫描部分失败: %s", "; ".join(errors[:8]))
        except Exception:  # noqa: BLE001
            logger.exception("后台实例扫描异常")

    task.add_done_callback(completed)


@router.get("", response_model=list[InstanceOut])
async def list_instances(
    credential_id: int | None = Query(None, description="仅扫描指定凭证；空=全部凭证"),
    refresh: bool = Query(False, description="忽略短期缓存并重新扫描"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[InstanceOut]:
    if not user.credentials:
        raise HTTPException(status_code=400, detail="请先绑定 AWS 凭证")

    creds = list(user.credentials)
    if credential_id is not None:
        creds = [c for c in creds if c.id == credential_id]
        if not creds:
            raise HTTPException(status_code=404, detail="凭证不存在")

    sem = asyncio.Semaphore(5)
    cache_ttl = max(5, get_settings().instance_cache_ttl_seconds)
    raw_items: list[tuple[int, str | None, dict]] = []
    errors: list[str] = []

    async def fetch_for_cred(cred) -> tuple[list[tuple[int, str | None, dict]], list[str]]:
        key = (user.id, cred.id)
        request_started = monotonic()
        cached = instance_cache.get_snapshot(key)
        if not refresh and instance_cache.is_fresh(cached, cache_ttl):
            return [
                (cred.id, cred.account_label, raw) for raw in cached.all_instances()
            ], []

        try:
            ak, sk, _ = get_user_aws_keys_and_cred(user, cred.id)
        except (NoCredentialsError, RuntimeError) as exc:
            if cached:
                return [
                    (cred.id, cred.account_label, raw) for raw in cached.all_instances()
                ], [f"凭证#{cred.id}: {exc}（已返回缓存）"]
            return [], [f"凭证#{cred.id}: {exc}"]

        scan = _scan_credential_instances(
            key,
            cred.id,
            ak,
            sk,
            sem,
            cache_ttl,
            request_started,
            refresh,
        )
        if cached and not refresh:
            # Stale-while-revalidate: keep navigation fast and refresh for the next request.
            _track_background_scan(asyncio.create_task(scan))
            return [
                (cred.id, cred.account_label, raw) for raw in cached.all_instances()
            ], []

        snapshot, local_errors = await scan
        if not snapshot:
            return [], local_errors
        return [
            (cred.id, cred.account_label, raw) for raw in snapshot.all_instances()
        ], local_errors

    gathered = await asyncio.gather(*[fetch_for_cred(c) for c in creds])
    for items, errs in gathered:
        raw_items.extend(items)
        errors.extend(errs)

    # SQLAlchemy Session 非并发安全：统一在主协程组装输出
    instances = [
        _to_out(db, user, raw, cred_id, label) for cred_id, label, raw in raw_items
    ]
    # Keep display reads independent of the collector's SQLite write transaction.
    for cred in creds:
        _track_background_scan(asyncio.create_task(_remember_addresses(
            user.id, cred.id, [raw for cid, _label, raw in raw_items if cid == cred.id],
        )))
    instances.sort(key=lambda x: (x.region, x.name, x.credential_id or 0))
    if not instances and errors:
        raise HTTPException(status_code=400, detail="获取实例失败: " + "; ".join(errors[:8]))
    if errors:
        logger.warning("实例扫描部分失败: %s", "; ".join(errors[:8]))
    return instances


@router.get("/{region}/{name}", response_model=InstanceOut)
async def get_instance(
    region: str,
    name: str,
    credential_id: int | None = Query(None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InstanceOut:
    ak, sk, cred = _keys(user, credential_id)
    try:
        raw = await asyncio.to_thread(ls.get_instance, ak, sk, region, name)
    except ls.LightsailError as exc:
        raise HTTPException(status_code=400, detail=exc.message)
    instance_cache.upsert_instance((user.id, cred.id), raw)
    _track_background_scan(asyncio.create_task(_remember_addresses(user.id, cred.id, [raw])))
    return _to_out(db, user, raw, cred.id, cred.account_label)


@router.get("/{region}/{name}/credentials", response_model=InstanceCredentialsOut)
def get_instance_credentials(
    region: str,
    name: str,
    credential_id: int | None = Query(None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InstanceCredentialsOut:
    setting = get_setting(db, user.id, region, name, credential_id)
    if setting is None:
        raise HTTPException(status_code=404, detail="实例不存在或无权查看登录密码")

    root_password: str | None = None
    if setting.root_password_enc:
        try:
            root_password = decrypt_secret(setting.root_password_enc)
        except RuntimeError as exc:
            _log(
                db,
                user.id,
                "view_instance_password",
                region,
                name,
                "error",
                "实例登录密码解密失败",
            )
            db.commit()
            raise HTTPException(status_code=500, detail="实例登录密码解密失败") from exc

    _log(
        db,
        user.id,
        "view_instance_password",
        region,
        name,
        "success",
        "已查看实例登录密码" if root_password is not None else "该实例未记录登录密码",
    )
    db.commit()
    return InstanceCredentialsOut(root_password=root_password)


_exec_running: set[tuple[int, int, str, str]] = set()


@router.post("/{region}/{name}/exec", response_model=InstanceExecOut)
async def exec_command(
    region: str,
    name: str,
    body: InstanceExecRequest,
    credential_id: int | None = Query(None),
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> InstanceExecOut:
    _reject_external_aws_operation(db, user.id, region, name, credential_id, "远程命令")
    setting = get_setting(db, user.id, region, name, credential_id)
    if setting is None:
        raise HTTPException(status_code=404, detail="实例不存在或无权操作")
    if not setting.root_password_enc:
        raise HTTPException(status_code=400, detail="该实例没有记录登录密码，无法通过 SSH 执行命令")
    try:
        password = decrypt_secret(setting.root_password_enc)
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail="实例登录密码解密失败") from exc

    ak, sk, cred = _keys(user, credential_id)
    try:
        raw = await asyncio.to_thread(ls.get_instance, ak, sk, region, name)
    except ls.LightsailError as exc:
        raise HTTPException(status_code=400, detail=exc.message)
    if ls._is_windows_platform(None, raw.get("blueprint_id")):
        raise HTTPException(status_code=400, detail="远程命令只支持 Linux 实例")
    if raw.get("state") != "running":
        raise HTTPException(status_code=400, detail="实例未在运行，无法执行命令")
    host = raw.get("public_ip")
    if not host:
        raise HTTPException(status_code=400, detail="实例没有公网 IP，无法执行命令")

    user_id, cred_id = user.id, cred.id
    key = (user_id, cred_id, region, name)
    if key in _exec_running:
        raise HTTPException(status_code=409, detail="该实例上已有命令在执行，请等它结束")
    # Release the read snapshot before a potentially long SSH session.
    db.rollback()
    _exec_running.add(key)
    try:
        result = await remote_exec.run_command(
            host, password, body.command, timeout=body.timeout_seconds
        )
    except remote_exec.RemoteExecError as exc:
        await asyncio.to_thread(command_audit.record, user_id, "exec_command", region, name, "error", "远程脚本 / 命令连接失败（不记录命令正文）")
        raise HTTPException(status_code=400, detail=exc.message)
    finally:
        _exec_running.discard(key)

    if result.timed_out:
        outcome = f"执行超过 {body.timeout_seconds} 秒，已尝试终止"
    else:
        outcome = f"退出码 {result.exit_status}"
    audit_saved = await asyncio.to_thread(
        command_audit.record, user_id, "exec_command", region, name,
        "success" if not result.timed_out and result.exit_status == 0 else "error",
        f"远程脚本 / 命令已执行（不记录正文或输出）；{outcome}",
    )
    return InstanceExecOut(
        audit_saved=audit_saved,
        exit_status=result.exit_status,
        stdout=result.stdout,
        stderr=result.stderr,
        truncated=result.truncated,
        timed_out=result.timed_out,
        duration_ms=result.duration_ms,
    )


@router.get("/{region}/{name}/firewall")
async def check_firewall(
    region: str,
    name: str,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
    credential_id: int | None = Query(None),
) -> dict:
    _reject_external_aws_operation(db, user.id, region, name, credential_id, "检查防火墙")
    ak, sk, cred = _keys(user, credential_id)
    try:
        return await asyncio.to_thread(instance_maintenance.check_ports, ak, sk, region, name)
    except ls.LightsailError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc


@router.post("/{region}/{name}/open-ports", response_model=OperationResult)
async def reopen_ports(
    region: str,
    name: str,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
    credential_id: int | None = Query(None),
) -> OperationResult:
    _reject_external_aws_operation(db, user.id, region, name, credential_id, "开放端口")
    ak, sk, cred = _keys(user, credential_id)
    lock = instance_operation_lock(user.id, cred.id, region, name)
    if not lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="该实例正在执行其他操作")
    try:
        raw = await asyncio.to_thread(ls.get_instance, ak, sk, region, name)
        if raw.get("state") != "running":
            raise HTTPException(status_code=400, detail="请先开机并等待实例运行后再开放端口")
        await asyncio.to_thread(instance_maintenance.open_ports, ak, sk, region, name)
        _log(db, user.id, "open_instance_ports", region, name, "success", f"全部协议和 IPv4/IPv6 端口已放行并读回校验 (credential=#{cred.id})")
        db.commit()
        return OperationResult(region=region, name=name, message="全部防火墙端口已开放并验证")
    except ls.LightsailError as exc:
        _log(db, user.id, "open_instance_ports", region, name, "error", exc.message)
        db.commit()
        raise HTTPException(status_code=400, detail=exc.message) from exc
    finally:
        lock.release()


@router.post("/{region}/{name}/password", response_model=InstancePasswordUpdateResult)
async def update_login_password(
    region: str,
    name: str,
    body: InstancePasswordUpdate,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
    credential_id: int | None = Query(None),
) -> InstancePasswordUpdateResult:
    _reject_external_aws_operation(db, user.id, region, name, credential_id, "修改密码")
    try:
        ls._validate_instance_password(body.new_password, windows=False)
    except ls.LightsailError as exc:
        raise HTTPException(status_code=422, detail=exc.message) from exc
    ak, sk, cred = _keys(user, credential_id)
    lock = instance_operation_lock(user.id, cred.id, region, name)
    if not lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="该实例正在执行其他操作")
    exec_key = (user.id, cred.id, region, name)
    owns_exec_slot = False
    try:
        if exec_key in _exec_running:
            raise HTTPException(status_code=409, detail="请等待正在执行的远程命令结束")
        _exec_running.add(exec_key)
        owns_exec_slot = True
        raw = await asyncio.to_thread(ls.get_instance, ak, sk, region, name)
        if ls._is_windows_platform(None, raw.get("blueprint_id")):
            raise HTTPException(status_code=400, detail="在线修改密码目前支持 Linux 实例")
        if raw.get("state") != "running" or not raw.get("public_ip"):
            raise HTTPException(status_code=400, detail="实例需运行并具有公网 IP")
        setting = get_setting(db, user.id, region, name, cred.id)
        current_password = None if body.use_temporary_key else body.current_password
        if not body.use_temporary_key and not current_password and setting and setting.root_password_enc:
            try:
                current_password = decrypt_secret(setting.root_password_enc)
            except RuntimeError:
                raise HTTPException(status_code=400, detail="原密码无法解密，请填写当前 root 密码")
        access = None
        if not current_password:
            access = await asyncio.to_thread(instance_maintenance.temporary_access, ak, sk, region, name)
        encrypted = encrypt_secret(body.new_password)
        verified = await instance_maintenance.change_password(
            raw["public_ip"], body.new_password, current_password=current_password, access=access
        )
        if setting is None:
            setting = InstanceSetting(
                user_id=user.id, credential_id=cred.id, region=region,
                instance_name=name, auto_stop_on_limit=bool(user.auto_stop_on_limit_default),
            )
            db.add(setting)
        setting.root_password_enc = encrypted
        message = "登录密码已修改、加密保存，并验证新密码可登录" if verified else "修改指令已完成，新密码已加密保存；SSH 登录校验未通过，请检查 SSH 配置或网络后使用新密码核对"
        _log(db, user.id, "update_instance_password", region, name, "success" if verified else "partial", f"{message} (credential=#{cred.id})")
        db.commit()
        instance_cache.drop((user.id, cred.id))
        return InstancePasswordUpdateResult(region=region, name=name, message=message, password_verified=verified)
    except (ls.LightsailError, remote_exec.RemoteExecError) as exc:
        message = exc.message
        _log(db, user.id, "update_instance_password", region, name, "error", message)
        db.commit()
        raise HTTPException(status_code=400, detail=message) from exc
    finally:
        if owns_exec_slot:
            _exec_running.discard(exec_key)
        lock.release()


@router.post("", response_model=CreateInstanceResponse)
async def create_instance(
    body: InstanceCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CreateInstanceResponse:
    ak, sk, cred = _keys(user, body.credential_id)
    has_panel_linkage = bool(body.xiaov2board_node_id)
    if has_panel_linkage and not user.is_admin:
        raise HTTPException(status_code=403, detail="只有管理员可以绑定 Xiaov2board 节点")
    if has_panel_linkage and not body.allocate_static_ip:
        raise HTTPException(status_code=400, detail="节点联动时必须同时分配静态 IP")
    if body.auto_change_ip and not body.monitor_enabled:
        raise HTTPException(status_code=400, detail="开启自动换 IP 前必须先开启定时探测")
    if body.auto_change_ip and not has_panel_linkage:
        raise HTTPException(status_code=400, detail="双信号自动换 IP 要求先绑定面板节点")
    bound_setting = _validate_unique_node_binding(
        db,
        user.id,
        body.xiaov2board_node_type,
        body.xiaov2board_node_id,
        takeover_bound_node=body.takeover_bound_node,
    )
    try:
        eff = startup_scripts.effective_for(
            startup_scripts.load_default(db),
            script=body.startup_script,
            mode=body.startup_script_mode,
            variables=startup_scripts.check_variables(body.startup_variables),
        )
        startup_scripts.validate_effective(
            eff, platform=body.platform, blueprint_id=body.blueprint_id
        )
        rendered_script = (
            startup_scripts.prepare(
                eff,
                node_id=body.xiaov2board_node_id,
                region=body.region,
                instance_name=body.instance_name,
            )
            if eff
            else None
        )
    except ls.LightsailError as exc:
        raise HTTPException(status_code=422, detail=exc.message) from exc
    root_password = body.password or _generate_instance_password()
    root_password_enc = encrypt_secret(root_password)
    lock = instance_operation_lock(user.id, cred.id, body.region, body.instance_name)
    if not lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="该实例正在执行其他操作，请稍后")
    try:
        if body.retry_only_if_missing:
            await asyncio.to_thread(ls.assert_instance_missing, ak, sk, body.region, body.instance_name)
        result = await _create_instance_resource(
            ak,
            sk,
            region=body.region,
            instance_name=body.instance_name,
            blueprint_id=body.blueprint_id,
            bundle_id=body.bundle_id,
            availability_zone=body.availability_zone,
            allocate_static_ip=body.allocate_static_ip,
            root_password=root_password,
            platform=body.platform,
            open_all_ports=body.open_all_ports,
            startup_script=rendered_script,
            startup_script_mode=eff.mode if eff else "once",
        )
        # 写入默认设置（含用户级 auto_stop 默认）
        setting = get_setting(db, user.id, body.region, body.instance_name, cred.id)
        if setting is None:
            setting = InstanceSetting(
                user_id=user.id,
                credential_id=cred.id,
                region=body.region,
                instance_name=body.instance_name,
                auto_stop_on_limit=bool(user.auto_stop_on_limit_default),
            )
            db.add(setting)
        setting.monitor_enabled = bool(body.monitor_enabled)
        setting.root_password_enc = root_password_enc
        setting.monitor_port = int(body.monitor_port)
        setting.monitor_failure_threshold = int(body.monitor_failure_threshold)
        setting.monitor_cooldown_minutes = int(body.monitor_cooldown_minutes)
        setting.auto_change_ip = bool(body.auto_change_ip)
        setting.xiaov2board_node_id = body.xiaov2board_node_id
        setting.xiaov2board_node_type = body.xiaov2board_node_type
        startup_scripts.store_script(setting, body.startup_script)
        setting.startup_script_mode = (
            body.startup_script_mode if (body.startup_script or "").strip() else None
        )
        startup_scripts.store_variables(setting, body.startup_variables)
        startup_scripts.mark_applied(db, setting)
        panel_message = ""
        takeover_message = ""
        firewall_ok = bool(result.get("firewall_ok", True))
        if not firewall_ok:
            # Pointing the node at a box whose ports are closed would cut clients off.
            setting.monitor_status = "error"
            setting.monitor_message = (
                f"实例已创建，但防火墙未放行: {result.get('firewall_error')}"
            )
            if body.xiaov2board_node_id and body.xiaov2board_node_type:
                panel_message = "，已跳过面板节点绑定（防火墙未放行），请放行端口后到监控设置重试"
        elif body.xiaov2board_node_id and body.xiaov2board_node_type:
            try:
                await _bind_node_to_new_instance(
                    ak,
                    sk,
                    region=body.region,
                    instance_name=body.instance_name,
                    node_type=body.xiaov2board_node_type,
                    node_id=body.xiaov2board_node_id,
                )
                panel_message = "，已绑定并同步面板节点"
            except Exception as exc:  # noqa: BLE001
                setting.monitor_status = "error"
                setting.monitor_message = f"实例已创建，但面板节点同步失败: {exc}"
                panel_message = f"，面板节点同步失败，请到监控设置重试: {exc}"
        if bound_setting is not None and bound_setting is not setting:
            old_region = bound_setting.region
            old_name = bound_setting.instance_name
            bound_setting.xiaov2board_node_id = None
            bound_setting.xiaov2board_node_type = None
            _log(
                db,
                user.id,
                "takeover_node_binding",
                old_region,
                f"{body.xiaov2board_node_type}#{body.xiaov2board_node_id}",
                "success",
                (
                    f"节点已从 {old_region}/{old_name} 接管到 "
                    f"{body.region}/{body.instance_name}"
                ),
            )
            takeover_message = (
                f"，已从 {old_region}/{old_name} 接管节点，"
                "请确认旧实例已停止后再删除"
            )
        _log(
            db,
            user.id,
            "create_instance",
            body.region,
            body.instance_name,
            "success" if firewall_ok else "error",
            f"{result.get('message')} (credential=#{cred.id})",
        )
        db.commit()
        instance_cache.drop((user.id, cred.id))
        return CreateInstanceResponse(
            name=result["name"],
            region=result["region"],
            credential_id=cred.id,
            static_ip_name=result.get("static_ip_name"),
            firewall_ok=firewall_ok,
            message=(result.get("message") or "已提交") + panel_message + takeover_message,
        )
    except ls.LightsailError as exc:
        _log(db, user.id, "create_instance", body.region, body.instance_name, "error", exc.message)
        db.commit()
        if exc.code == "InstanceAlreadyExists":
            raise HTTPException(status_code=409, detail={"code": exc.code, "message": exc.message})
        raise HTTPException(status_code=400, detail=exc.message)
    finally:
        lock.release()


@router.post("/{region}/{name}/replace", response_model=CreateInstanceResponse)
async def replace_instance(
    region: str,
    name: str,
    body: InstanceReplaceRequest,
    credential_id: int | None = Query(None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CreateInstanceResponse:
    """Move one bound v2node to a newly created instance and stop the old one."""
    _reject_external_aws_operation(
        db, user.id, region, name, credential_id, "换机"
    )
    ak, sk, cred = _keys(user, credential_id)
    target_region = body.target_region or region
    if target_region == region and body.new_instance_name == name:
        raise HTTPException(status_code=400, detail="新实例名称不能与老实例相同")

    old_lock = instance_operation_lock(user.id, cred.id, region, name)
    new_lock = instance_operation_lock(
        user.id, cred.id, target_region, body.new_instance_name
    )
    if not old_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="老实例正在执行其他操作，请稍后")
    new_lock_acquired = False
    try:
        if not new_lock.acquire(blocking=False):
            raise HTTPException(status_code=409, detail="新实例正在执行其他操作，请稍后")
        new_lock_acquired = True

        # All validation and userData preflight happen before creating any resource.
        old_setting = get_setting(db, user.id, region, name, cred.id)
        if (
            old_setting is None
            or old_setting.xiaov2board_node_type != "v2node"
            or not old_setting.xiaov2board_node_id
        ):
            raise HTTPException(
                status_code=400, detail="老实例必须先绑定可自动部署的 v2node 节点"
            )
        node_id = int(old_setting.xiaov2board_node_id)
        try:
            old_raw = await asyncio.to_thread(ls.get_instance, ak, sk, region, name)
            old_ip = str(old_raw.get("public_ip") or "").strip()
            blueprint_id = str(old_raw.get("blueprint_id") or "").strip()
            bundle_id = str(body.bundle_id or old_raw.get("bundle_id") or "").strip()
            if not old_ip:
                raise RuntimeError("老实例没有公网 IP，无法保证失败回滚")
            if not blueprint_id or not bundle_id:
                raise RuntimeError("无法读取老实例的镜像或套餐信息")
            target_instances = await asyncio.to_thread(
                ls.list_instances_in_region, ak, sk, target_region
            )
            if any(item.get("name") == body.new_instance_name for item in target_instances):
                raise RuntimeError(
                    f"目标区域 {target_region} 已存在实例 {body.new_instance_name}"
                )
            if get_setting(
                db,
                user.id,
                target_region,
                body.new_instance_name,
                cred.id,
            ) is not None:
                raise RuntimeError("新实例名称存在遗留设置记录，请先清理")
            root_password = _generate_instance_password()
            root_password_enc = encrypt_secret(root_password)
            # The reused node may already use a domain host; plan its address move
            # (panel host rewrite, or dnsmgr A record) before creating anything.
            endpoint_plan = await asyncio.to_thread(
                node_endpoint.plan_ip_change, "v2node", node_id, old_ip
            )
            # 新机靠开机脚本装 v2node 并落地配置；没有脚本就会得到一台空机器。
            eff = startup_scripts.effective(db, old_setting)
            if eff is None and not body.allow_empty_startup_script:
                raise RuntimeError(
                    "这台实例没有开机脚本，全局默认模板也没有设置，新机会是一台空机器、"
                    "不会监听任何端口。请先在「开机脚本模板」页设置默认模板，或给该实例设置脚本；"
                    "确实要建空机器时勾选「仍然继续」"
                )
            rendered_script = (
                startup_scripts.prepare(
                    eff,
                    node_id=node_id,
                    region=target_region,
                    instance_name=body.new_instance_name,
                )
                if eff
                else None
            )
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=f"换机前置校验失败: {exc}") from exc

        new_created = False
        panel_change_attempted = False
        old_stop_attempted = False
        try:
            result = await _create_instance_resource(
                ak,
                sk,
                region=target_region,
                instance_name=body.new_instance_name,
                blueprint_id=blueprint_id,
                bundle_id=bundle_id,
                availability_zone=(
                    old_raw.get("availability_zone")
                    if target_region == region
                    else None
                ),
                allocate_static_ip=True,
                root_password=root_password,
                platform=None,
                open_all_ports=True,
                startup_script=rendered_script,
                startup_script_mode=eff.mode if eff else "once",
            )
            new_created = True
            if not result.get("firewall_ok", True):
                raise RuntimeError(
                    f"新实例防火墙未放行，未切换节点也未停老机: {result.get('firewall_error')}"
                )
            new_raw = await asyncio.to_thread(
                ls.get_instance, ak, sk, target_region, body.new_instance_name
            )
            new_ip = str(new_raw.get("public_ip") or "").strip()
            if not new_ip:
                raise RuntimeError("新实例没有公网 IP")
            panel_change_attempted = True
            await asyncio.to_thread(node_endpoint.apply_ip_change, endpoint_plan, new_ip)

            # 开机脚本要跑几分钟服务才会监听：确认新机真的能连，才允许停老机。
            # 失败会抛错，走下面的回滚（节点地址改回老机，老机不停）。
            ready = await asyncio.to_thread(
                wait_until_reachable,
                new_ip,
                int(old_setting.monitor_port or 443),
                refused_is_reachable=await _node_uses_udp("v2node", node_id),
                timeout_seconds=body.ready_timeout_minutes * 60,
            )
            if not ready.get("reachable"):
                raise RuntimeError(
                    f"新实例在 {body.ready_timeout_minutes} 分钟内没有就绪，"
                    f"已把节点地址改回并保留老实例: {ready.get('message')}"
                )

            new_setting = _build_replacement_setting(
                old_setting,
                user_id=user.id,
                credential_id=cred.id,
                region=target_region,
                instance_name=body.new_instance_name,
                node_id=node_id,
                root_password_enc=root_password_enc,
                startup_applied_hash=startup_scripts.effective_hash(eff),
            )
            db.add(new_setting)
            old_setting.xiaov2board_node_id = None
            old_setting.xiaov2board_node_type = None

            old_stop_attempted = True
            await asyncio.to_thread(ls.stop_instance, ak, sk, region, name)
            success_message = (
                f"节点 v2node#{node_id} 已迁移到 {target_region}/"
                f"{body.new_instance_name}；老实例 {region}/{name} 已停止但未删除"
            )
            _log(
                db,
                user.id,
                "replace_instance",
                region,
                name,
                "success",
                success_message,
            )
            db.commit()
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            rollback_errors: list[str] = []
            if panel_change_attempted:
                try:
                    await asyncio.to_thread(
                        node_endpoint.rollback_ip_change, endpoint_plan, old_ip
                    )
                except Exception as rollback_exc:  # noqa: BLE001
                    rollback_errors.append(f"节点地址回滚失败: {rollback_exc}")
            if old_stop_attempted:
                try:
                    await asyncio.to_thread(ls.start_instance, ak, sk, region, name)
                except Exception as rollback_exc:  # noqa: BLE001
                    rollback_errors.append(f"老实例重启失败: {rollback_exc}")

            if new_created:
                failure_message = (
                    f"新实例 {body.new_instance_name} 已创建但部署未完成，请人工处理: {exc}"
                )
            else:
                failure_message = f"换机失败，未确认新实例已创建: {exc}"
            if rollback_errors:
                failure_message += "；" + "；".join(rollback_errors)
            _log(
                db,
                user.id,
                "replace_instance",
                region,
                name,
                "error",
                failure_message,
            )
            db.commit()
            raise HTTPException(status_code=400, detail=failure_message) from exc

        instance_cache.drop((user.id, cred.id))
        await asyncio.to_thread(
            notifications.send_notification,
            "replace_instance",
            "Lightsail 实例换机完成",
            success_message,
            {
                "old_region": region,
                "old_name": name,
                "new_region": target_region,
                "new_name": body.new_instance_name,
                "node_id": node_id,
                "old_ip": old_ip,
                "new_ip": new_ip,
            },
        )
        return CreateInstanceResponse(
            name=result["name"],
            region=result["region"],
            credential_id=cred.id,
            static_ip_name=result.get("static_ip_name"),
            message=success_message,
        )
    finally:
        if new_lock_acquired:
            new_lock.release()
        old_lock.release()


@router.post("/{region}/{name}/start", response_model=OperationResult)
async def start_instance(
    region: str,
    name: str,
    credential_id: int | None = Query(None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OperationResult:
    return await _simple_op(user, db, region, name, "start", ls.start_instance, credential_id)


@router.post("/{region}/{name}/stop", response_model=OperationResult)
async def stop_instance(
    region: str,
    name: str,
    credential_id: int | None = Query(None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OperationResult:
    return await _simple_op(user, db, region, name, "stop", ls.stop_instance, credential_id)


@router.post("/{region}/{name}/reboot", response_model=OperationResult)
async def reboot_instance(
    region: str,
    name: str,
    credential_id: int | None = Query(None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OperationResult:
    return await _simple_op(user, db, region, name, "reboot", ls.reboot_instance, credential_id)


async def _simple_op(
    user: User,
    db: Session,
    region: str,
    name: str,
    action: str,
    fn,
    credential_id: int | None,
) -> OperationResult:
    _reject_external_aws_operation(
        db, user.id, region, name, credential_id, action
    )
    ak, sk, cred = _keys(user, credential_id)
    lock = instance_operation_lock(user.id, cred.id, region, name)
    if not lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="该实例正在执行其他操作，请稍后")
    labels = {"start": "开机", "stop": "关机", "reboot": "重启"}
    try:
        await asyncio.to_thread(fn, ak, sk, region, name)
        next_state = {"start": "starting", "stop": "stopping", "reboot": "pending"}.get(
            action, "pending"
        )
        instance_cache.update_instance_fields(
            (user.id, cred.id), region, name, state=next_state
        )
        instance_cache.invalidate((user.id, cred.id))
        msg = f"{labels.get(action, action)}请求已提交，状态稍后刷新"
        _log(db, user.id, action, region, name, "success", msg)
        db.commit()
        return OperationResult(message=msg, region=region, name=name)
    except ls.LightsailError as exc:
        _log(db, user.id, action, region, name, "error", exc.message)
        db.commit()
        raise HTTPException(status_code=400, detail=exc.message)
    finally:
        lock.release()


@router.post("/{region}/{name}/change-ip", response_model=ChangeIpResponse)
async def change_ip(
    region: str,
    name: str,
    credential_id: int | None = Query(None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChangeIpResponse:
    _reject_external_aws_operation(
        db, user.id, region, name, credential_id, "换 IP"
    )
    ak, sk, cred = _keys(user, credential_id)
    lock = instance_operation_lock(user.id, cred.id, region, name)
    if not lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="该实例正在执行其他操作，请稍后")
    try:
        setting = get_setting(db, user.id, region, name, cred.id)
        has_panel_binding = bool(setting and setting.xiaov2board_node_id)
        endpoint_plan: node_endpoint.EndpointPlan | None = None
        if has_panel_binding:
            current = await asyncio.to_thread(ls.get_instance, ak, sk, region, name)
            if not current.get("is_static_ip") or not current.get("static_ip_name"):
                raise ls.LightsailError("绑定面板节点后换 IP 要求实例先使用静态 IP")
            if not setting.xiaov2board_node_type:
                raise ls.LightsailError("已绑定 Xiaov2board 节点 ID，但未选择节点类型")
            # Decide panel-host vs DNS-record update before any AWS mutation.
            try:
                endpoint_plan = await asyncio.to_thread(
                    node_endpoint.plan_ip_change,
                    setting.xiaov2board_node_type,
                    setting.xiaov2board_node_id,
                    current.get("public_ip"),
                )
            except Exception as exc:  # noqa: BLE001
                raise ls.LightsailError(f"未换 IP：{exc}") from exc
        result = await asyncio.to_thread(
            ls.change_static_ip,
            ak,
            sk,
            region,
            name,
            not has_panel_binding,
        )
        if has_panel_binding:
            old_sip = result.get("old_static_ip_name")
            new_sip = result.get("static_ip_name")
            old_ip = result.get("old_ip")
            new_ip = result.get("new_ip")
            endpoint_changed = False
            try:
                if not setting or not setting.xiaov2board_node_type or not new_ip:
                    raise RuntimeError("Xiaov2board 节点绑定不完整或 AWS 未返回新 IP")
                udp_node = await _node_uses_udp(
                    setting.xiaov2board_node_type, setting.xiaov2board_node_id
                )
                check = await asyncio.to_thread(
                    probe_tcp, new_ip, setting.monitor_port, refused_is_reachable=udp_node
                )
                if not check["reachable"]:
                    await asyncio.sleep(3)
                    check = await asyncio.to_thread(
                        probe_tcp, new_ip, setting.monitor_port, refused_is_reachable=udp_node
                    )
                if not check["reachable"]:
                    raise RuntimeError(f"新 IP 连通性验证失败: {check['message']}")
                if endpoint_plan is None:
                    raise RuntimeError("节点地址变更计划丢失")
                endpoint_changed = True
                await asyncio.to_thread(
                    node_endpoint.apply_ip_change, endpoint_plan, new_ip
                )
                if old_sip:
                    await asyncio.to_thread(ls.release_static_ip, ak, sk, region, old_sip)
            except Exception as exc:  # noqa: BLE001
                if old_sip and new_sip:
                    await asyncio.to_thread(
                        ls.restore_static_ip_change,
                        ak,
                        sk,
                        region,
                        name,
                        old_sip,
                        new_sip,
                    )
                if endpoint_changed and old_ip and endpoint_plan is not None:
                    try:
                        await asyncio.to_thread(
                            node_endpoint.rollback_ip_change, endpoint_plan, old_ip
                        )
                    except Exception:  # noqa: BLE001
                        logger.exception("手动换 IP 后回滚节点地址（面板或 DNS）失败")
                raise ls.LightsailError(f"节点地址同步失败，已尝试恢复旧 IP: {exc}") from exc
        cache_fields = {
            "is_static_ip": True,
            "static_ip_name": result.get("static_ip_name"),
        }
        if result.get("new_ip"):
            cache_fields["public_ip"] = result["new_ip"]
        instance_cache.update_instance_fields(
            (user.id, cred.id), region, name, **cache_fields
        )
        instance_cache.invalidate((user.id, cred.id))
        _log(
            db,
            user.id,
            "change_ip",
            region,
            name,
            "success",
            f"{result.get('old_ip')} -> {result.get('new_ip')} (cred=#{cred.id})",
        )
        db.commit()
        await asyncio.to_thread(
            notifications.send_notification,
            "change_ip",
            "Lightsail IP 已更换",
            f"{region}/{name}: {result.get('old_ip')} -> {result.get('new_ip')}",
            {"region": region, "name": name, "credential_id": cred.id},
        )
        return ChangeIpResponse(**result)
    except ls.LightsailError as exc:
        status = 409 if exc.code == "Pending" else 400
        _log(db, user.id, "change_ip", region, name, "error", exc.message)
        db.commit()
        raise HTTPException(status_code=status, detail=exc.message)
    finally:
        lock.release()


@router.delete("/{region}/{name}", response_model=OperationResult)
async def delete_instance(
    region: str,
    name: str,
    credential_id: int | None = Query(None),
    panel_action: str = Query("keep", pattern="^(keep|disable|delete)$"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OperationResult:
    _reject_external_aws_operation(
        db, user.id, region, name, credential_id, "删除"
    )
    ak, sk, cred = _keys(user, credential_id)
    lock = instance_operation_lock(user.id, cred.id, region, name)
    if not lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="该实例正在执行其他操作，请稍后")
    try:
        setting = get_setting(db, user.id, region, name, cred.id)
        result = await asyncio.to_thread(
            ls.delete_instance_and_static_ips, ak, sk, region, name
        )
        panel_warning = ""
        if (
            setting
            and setting.xiaov2board_node_id
            and setting.xiaov2board_node_type
            and panel_action != "keep"
        ):
            try:
                if panel_action == "disable":
                    await asyncio.to_thread(
                        xiaov2board.set_node_enabled,
                        setting.xiaov2board_node_type,
                        setting.xiaov2board_node_id,
                        False,
                    )
                else:
                    await asyncio.to_thread(
                        xiaov2board.delete_node,
                        setting.xiaov2board_node_type,
                        setting.xiaov2board_node_id,
                    )
                result["message"] = (
                    (result.get("message") or "实例已删除")
                    + ("；面板节点已停用" if panel_action == "disable" else "；面板节点已删除")
                )
            except Exception as exc:  # noqa: BLE001
                panel_warning = f"；面板节点清理失败，请在面板联动页处理: {exc}"
                result["message"] = (result.get("message") or "实例已删除") + panel_warning
        if setting:
            setting.root_password_enc = None
            db.delete(setting)
        instance_cache.remove_instance((user.id, cred.id), region, name)
        _log(db, user.id, "delete_instance", region, name, "success", result.get("message"))
        db.commit()
        return OperationResult(message=result.get("message") or "已删除", region=region, name=name)
    except ls.LightsailError as exc:
        _log(db, user.id, "delete_instance", region, name, "error", exc.message)
        db.commit()
        raise HTTPException(status_code=400, detail=exc.message)
    finally:
        lock.release()


@router.patch("/batch/traffic-limits", response_model=BatchTrafficLimitsOut)
def batch_update_traffic_limits(
    body: BatchTrafficLimitsUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BatchTrafficLimitsOut:
    # Sync route runs in FastAPI's worker pool. No AWS calls and no ORM session
    # is shared between threads; the whole validated batch uses one transaction.
    identities = [(item.credential_id, item.region, item.name) for item in body.items]
    if len(set(identities)) != len(identities):
        raise HTTPException(status_code=422, detail="批次包含重复设备")
    credential_ids = {item.credential_id for item in body.items}
    owned = {
        row[0] for row in db.query(AwsCredential.id).filter(
            AwsCredential.user_id == user.id, AwsCredential.id.in_(credential_ids)
        ).all()
    }
    if owned != credential_ids:
        raise HTTPException(status_code=403, detail="批次包含无权操作的凭证")
    settings = {
        (setting.credential_id, setting.region, setting.instance_name): setting
        for setting in db.query(InstanceSetting).filter(
            InstanceSetting.user_id == user.id,
            InstanceSetting.credential_id.in_(credential_ids),
        ).all()
    }
    try:
        for item, identity in zip(body.items, identities):
            setting = settings.get(identity)
            if setting is None:
                setting = InstanceSetting(
                    user_id=user.id, credential_id=item.credential_id,
                    region=item.region, instance_name=item.name,
                )
            setting.monthly_limit_gb = item.monthly_limit_gb
            setting.auto_stop_on_limit = item.auto_stop_on_limit
            db.add(setting)
        _log(db, user.id, "batch_update_traffic_limits", None, None,
             "success", f"批量保存 {len(body.items)} 台设备流量门限")
        db.commit()
    except Exception:
        db.rollback()
        raise
    return BatchTrafficLimitsOut(items=body.items)


@router.patch("/{region}/{name}/settings", response_model=InstanceOut)
async def update_settings(
    region: str,
    name: str,
    body: InstanceSettingsUpdate,
    credential_id: int | None = Query(None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InstanceOut:
    external_setting = _external_setting_for_aws_route(
        db, user.id, region, name, credential_id
    )
    if external_setting is not None:
        if body.auto_change_ip is True:
            raise HTTPException(status_code=400, detail="外部节点不支持 AWS 自动换 IP")
        raise HTTPException(status_code=400, detail="请在外部节点页面修改该节点")
    ak, sk, cred = _keys(user, credential_id)
    panel_fields = {"xiaov2board_node_id", "xiaov2board_node_type"}
    if panel_fields.intersection(body.model_fields_set) and not user.is_admin:
        raise HTTPException(status_code=403, detail="只有管理员可以绑定 Xiaov2board 节点")
    setting = get_setting(db, user.id, region, name, cred.id)
    if setting is None:
        setting = InstanceSetting(
            user_id=user.id,
            credential_id=cred.id,
            region=region,
            instance_name=name,
            auto_stop_on_limit=bool(user.auto_stop_on_limit_default),
        )
        db.add(setting)
    requested_type = (
        body.xiaov2board_node_type
        if "xiaov2board_node_type" in body.model_fields_set
        else setting.xiaov2board_node_type
    )
    requested_id = (
        body.xiaov2board_node_id
        if "xiaov2board_node_id" in body.model_fields_set
        else setting.xiaov2board_node_id
    )
    _validate_unique_node_binding(db, user.id, requested_type, requested_id, setting.id)
    script_fields = {"startup_script", "startup_script_mode", "startup_variables"}
    if script_fields.intersection(body.model_fields_set):
        try:
            startup_scripts.validate_effective(
                startup_scripts.effective_for(
                    startup_scripts.load_default(db),
                    script=body.startup_script
                    if "startup_script" in body.model_fields_set
                    else startup_scripts.read_script(setting),
                    mode=body.startup_script_mode
                    if "startup_script_mode" in body.model_fields_set
                    else setting.startup_script_mode,
                    variables=startup_scripts.check_variables(body.startup_variables)
                    if "startup_variables" in body.model_fields_set
                    else startup_scripts.read_variables(setting),
                )
            )
        except ls.LightsailError as exc:
            raise HTTPException(status_code=422, detail=exc.message) from exc
    if body.auto_change_ip is True and not (
        body.monitor_enabled if body.monitor_enabled is not None else setting.monitor_enabled
    ):
        raise HTTPException(status_code=400, detail="开启自动换 IP 前必须先开启定时探测")
    if (
        body.auto_change_ip is True
        and not requested_id
    ):
        raise HTTPException(status_code=400, detail="双信号自动换 IP 要求先绑定面板节点")
    if panel_fields.intersection(body.model_fields_set) and requested_id and requested_type:
        try:
            raw_for_binding = await asyncio.to_thread(ls.get_instance, ak, sk, region, name)
            public_ip = raw_for_binding.get("public_ip")
            if not public_ip:
                raise RuntimeError("实例没有公网 IP")
            # A domain host must keep its domain; only its DNS record follows the instance.
            binding_plan = await asyncio.to_thread(
                node_endpoint.plan_ip_change, requested_type, requested_id, None
            )
            await asyncio.to_thread(node_endpoint.apply_ip_change, binding_plan, public_ip)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=f"绑定节点失败: {exc}") from exc
    if "monthly_limit_gb" in body.model_fields_set:
        setting.monthly_limit_gb = body.monthly_limit_gb
    if "auto_stop_on_limit" in body.model_fields_set and body.auto_stop_on_limit is not None:
        setting.auto_stop_on_limit = bool(body.auto_stop_on_limit)
    if "note" in body.model_fields_set:
        setting.note = body.note
    for field in (
        "monitor_enabled",
        "monitor_port",
        "monitor_failure_threshold",
        "monitor_cooldown_minutes",
        "auto_change_ip",
        "xiaov2board_node_id",
        "xiaov2board_node_type",
        "startup_script_mode",
    ):
        if field in body.model_fields_set:
            setattr(setting, field, getattr(body, field))
    if "startup_script" in body.model_fields_set:
        startup_scripts.store_script(setting, body.startup_script)
    if "startup_variables" in body.model_fields_set:
        startup_scripts.store_variables(setting, body.startup_variables)
    if not setting.monitor_enabled:
        setting.monitor_status = "disabled"
        setting.monitor_failures = 0
        setting.monitor_message = None
    db.add(setting)
    db.commit()

    try:
        raw = await asyncio.to_thread(ls.get_instance, ak, sk, region, name)
        return _to_out(db, user, raw, cred.id, cred.account_label)
    except ls.LightsailError:
        traffic = traffic_for_instance(db, user, region, name, cred.id)
        return InstanceOut(
            name=name,
            region=region,
            state="unknown",
            traffic=InstanceTraffic(**traffic) if traffic else None,
            monthly_limit_gb=setting.monthly_limit_gb,
            auto_stop_on_limit=bool(setting.auto_stop_on_limit),
            note=setting.note,
            credential_id=cred.id,
            account_label=cred.account_label,
            monitor_enabled=bool(setting.monitor_enabled),
            monitor_port=int(setting.monitor_port or 443),
            monitor_failure_threshold=int(setting.monitor_failure_threshold or 3),
            monitor_cooldown_minutes=int(setting.monitor_cooldown_minutes or 360),
            auto_change_ip=bool(setting.auto_change_ip),
            monitor_status=setting.monitor_status or "disabled",
            monitor_failures=int(setting.monitor_failures or 0),
            monitor_last_checked_at=setting.monitor_last_checked_at,
            monitor_last_change_at=setting.monitor_last_change_at,
            monitor_message=setting.monitor_message,
            xiaov2board_node_id=setting.xiaov2board_node_id,
            xiaov2board_node_type=setting.xiaov2board_node_type,
            **_startup_script_fields(db, setting),
        )


@router.get("/{region}/{name}/ip-change-plan", response_model=IpChangePlanOut)
async def ip_change_plan(
    region: str,
    name: str,
    credential_id: int | None = Query(None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> IpChangePlanOut:
    """Dry run: how would a node address follow this instance's next IP change?"""
    _, _, cred = _keys(user, credential_id)
    setting = get_setting(db, user.id, region, name, cred.id)
    if (
        setting is None
        or not user.is_admin
        or not setting.xiaov2board_node_id
        or not setting.xiaov2board_node_type
    ):
        return IpChangePlanOut(message="这台实例没有绑定面板节点，换 IP 不会联动任何地址")
    node_id, node_type = int(setting.xiaov2board_node_id), setting.xiaov2board_node_type
    try:
        plan = await asyncio.to_thread(node_endpoint.plan_ip_change, node_type, node_id, None)
    except node_endpoint.NodeEndpointError as exc:
        return IpChangePlanOut(bound=True, node_id=node_id, ok=False, message=str(exc))
    except Exception as exc:  # noqa: BLE001
        return IpChangePlanOut(
            bound=True, node_id=node_id, ok=False, message=f"读取面板节点失败: {exc}"
        )
    if plan.mode == "dns":
        action = "更新已有 A 记录" if plan.record_id else "记录不存在，将新建 A 记录"
        message = (
            f"节点 host 是域名 {plan.host}：换 IP 时只改 dnsmgr 里的 A 记录（{action}），"
            "面板 host 保持域名不变"
        )
    else:
        message = (
            f"节点 host 是 IP {plan.host}：换 IP 时会把面板里的 host 改成新 IP"
            if plan.host
            else "节点没有填写 host：换 IP 时会把新 IP 写进面板"
        )
    return IpChangePlanOut(
        bound=True, node_id=node_id, host=plan.host or None, mode=plan.mode, ok=True, message=message
    )


@router.post("/{region}/{name}/probe", response_model=ProbeResult)
async def probe_instance(
    region: str,
    name: str,
    port: int = Query(443, ge=1, le=65535),
    credential_id: int | None = Query(None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProbeResult:
    ak, sk, cred = _keys(user, credential_id)
    try:
        instance = await asyncio.to_thread(ls.get_instance, ak, sk, region, name)
    except ls.LightsailError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc
    public_ip = instance.get("public_ip")
    if not public_ip:
        raise HTTPException(status_code=400, detail="实例没有公网 IP")
    setting = get_setting(db, user.id, region, name, cred.id)
    udp_node = bool(setting) and await _node_uses_udp(
        setting.xiaov2board_node_type, setting.xiaov2board_node_id
    )
    result = await asyncio.to_thread(
        probe_tcp, public_ip, port, refused_is_reachable=udp_node
    )
    return ProbeResult(**result)


@router.post("/{region}/{name}/reset-system")
async def reset_system(
    region: str, name: str, body: InstanceResetRequest,
    credential_id: int = Query(...),
    user: User = Depends(get_current_admin), db: Session = Depends(get_db),
) -> dict:
    if not body.confirm_reset:
        raise HTTPException(status_code=400, detail="请确认新建干净系统及原实例保留的影响")
    if body.new_instance_name == name:
        raise HTTPException(status_code=400, detail="重置通过新建实例实现，请使用不同的新实例名称")
    _reject_external_aws_operation(db, user.id, region, name, credential_id, "重置系统")
    ak, sk, cred = _keys(user, credential_id)
    old_lock = instance_operation_lock(user.id, cred.id, region, name)
    new_lock = instance_operation_lock(user.id, cred.id, region, body.new_instance_name)
    if not old_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="原实例正在执行其他操作")
    new_acquired = False
    created = False
    try:
        if not new_lock.acquire(blocking=False):
            raise HTTPException(status_code=409, detail="新实例正在执行其他操作，请先核对已有请求")
        new_acquired = True
        old = await asyncio.to_thread(ls.get_instance, ak, sk, region, name)
        if old.get("state") not in {"running", "stopped"}:
            raise HTTPException(status_code=400, detail="原实例状态正在变化，请等待运行或停止后再重置")
        setting = get_setting(db, user.id, region, name, cred.id)
        if body.keep_static_ip:
            if not old.get("static_ip_name") or not old.get("public_ip"):
                raise HTTPException(status_code=400, detail="原实例没有可迁移的静态 IP，请选择使用新 IP")
            if setting and setting.xiaov2board_node_id:
                raise HTTPException(status_code=400, detail="原实例已绑定面板节点，请先解除绑定或选择新 IP；重置不会迁移节点服务")
        if get_setting(db, user.id, region, body.new_instance_name, cred.id):
            raise HTTPException(status_code=400, detail="新名称存在历史配置，请使用其他名称")
        platform = await asyncio.to_thread(system_reset.validate_target, ak, sk, region, body.blueprint_id, body.bundle_id)
        ls.build_password_user_data(body.password, platform=platform, blueprint_id=body.blueprint_id)
        if platform == "WINDOWS":
            groups = [
                any("a" <= ch <= "z" for ch in body.password),
                any("A" <= ch <= "Z" for ch in body.password),
                any(ch.isdigit() for ch in body.password),
                any(not ch.isalnum() for ch in body.password),
            ]
            if sum(groups) < 3 or "administrator" in body.password.lower():
                raise HTTPException(status_code=422, detail="Windows 密码需包含大小写字母、数字、符号中至少三类，且不能包含 Administrator")
        await asyncio.to_thread(ls.assert_instance_missing, ak, sk, region, body.new_instance_name)
        result = await asyncio.to_thread(
            ls.create_instance, ak, sk, region, body.new_instance_name,
            body.blueprint_id, body.bundle_id, None, False, body.password, platform, True, None, "once",
        )
        created = True
        # Persist the new login before attempting any IP migration. Never log the password.
        new_setting = InstanceSetting(
            user_id=user.id, credential_id=cred.id, region=region,
            instance_name=body.new_instance_name, root_password_enc=encrypt_secret(body.password),
            monitor_enabled=False, auto_change_ip=False,
            auto_stop_on_limit=bool(user.auto_stop_on_limit_default),
        )
        db.add(new_setting)
        db.commit()
        new_raw = await asyncio.to_thread(ls.get_instance, ak, sk, region, body.new_instance_name)
        ready = bool(result.get("firewall_ok")) and new_raw.get("state") == "running" and bool(new_raw.get("public_ip"))
        message = "干净系统实例已创建，新密码在首次启动初始化完成后生效。原实例和数据保留，原实例继续计费；节点及旧开机脚本未迁移。"
        complete = ready
        if not ready:
            message += " 新实例状态或防火墙待处理，未迁移原 IP，请到新实例详情检查。"
        elif body.keep_static_ip:
            try:
                await asyncio.to_thread(
                    system_reset.move_static_ip, ak, sk, region, old["static_ip_name"],
                    name, body.new_instance_name, old["public_ip"],
                )
                message += " 原静态 IP 已迁移并读回核实，原实例已失去此 IP。"
            except ls.LightsailError as exc:
                complete = False
                message += " " + exc.message
        else:
            message += " 新实例使用新的动态公网 IP，停止再启动后可能变化。"
        _log(db, user.id, "reset_system", region, name, "success" if complete else "error",
             f"新实例 {body.new_instance_name}；完成={complete}；保留静态IP={body.keep_static_ip}")
        db.commit()
        instance_cache.drop((user.id, cred.id))
        return {
            "name": body.new_instance_name, "region": region, "credential_id": cred.id,
            "complete": complete, "created": True, "message": message,
        }
    except ls.LightsailError as exc:
        _log(db, user.id, "reset_system", region, name, "error",
             f"新实例 {body.new_instance_name}；{exc.message}")
        db.commit()
        instance_cache.drop((user.id, cred.id))
        raise HTTPException(status_code=400, detail=(
            f"新实例 {body.new_instance_name} 已创建，请到详情检查，勿重复重置。"
            if created else f"重置未完成，请先核对新实例 {body.new_instance_name} 是否已创建，勿直接重复提交。"
        ) + exc.message) from exc
    finally:
        if new_acquired:
            new_lock.release()
        old_lock.release()


@router.post("/{region}/{name}/password/verify", response_model=InstancePasswordUpdateResult)
async def verify_login_password(
    region: str, name: str, body: InstancePasswordVerify,
    credential_id: int = Query(...),
    user: User = Depends(get_current_admin), db: Session = Depends(get_db),
) -> InstancePasswordUpdateResult:
    ak, sk, cred = _keys(user, credential_id)
    lock = instance_operation_lock(user.id, cred.id, region, name)
    if not lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="该实例正在执行其他操作，请完成后复测")
    try:
        raw = await asyncio.to_thread(ls.get_instance, ak, sk, region, name)
        if ls._is_windows_platform(None, raw.get("blueprint_id")) or str(raw.get("blueprint_id") or "").startswith("freebsd"):
            raise HTTPException(status_code=400, detail="密码复测目前支持 Linux root 登录")
        if raw.get("state") != "running" or not raw.get("public_ip"):
            raise HTTPException(status_code=400, detail="实例需运行并具有公网 IP")
        verified = await instance_maintenance.verify_password(raw["public_ip"], body.new_password)
        if verified:
            setting = get_setting(db, user.id, region, name, cred.id)
            if setting is None:
                setting = InstanceSetting(
                    user_id=user.id, credential_id=cred.id, region=region, instance_name=name,
                    auto_stop_on_limit=bool(user.auto_stop_on_limit_default),
                )
                db.add(setting)
            setting.root_password_enc = encrypt_secret(body.new_password)
        message = "新密码复测登录成功，已加密保存" if verified else "新密码复测登录未通过，请检查 SSH 配置、22 端口和密码；复测未修改服务器密码"
        _log(db, user.id, "verify_instance_password", region, name, "success" if verified else "error", message)
        db.commit()
        if verified:
            instance_cache.drop((user.id, cred.id))
        return InstancePasswordUpdateResult(region=region, name=name, message=message, password_verified=verified)
    except ls.LightsailError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc
    finally:
        lock.release()


@router.post("/{region}/{name}/login-test")
async def test_instance_login(
    region: str, name: str, body: InstanceLoginTest,
    credential_id: int = Query(...),
    user: User = Depends(get_current_admin), db: Session = Depends(get_db),
) -> dict:
    ak, sk, cred = _keys(user, credential_id)
    lock = instance_operation_lock(user.id, cred.id, region, name)
    if not lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="该实例正在执行其他操作，请完成后再测试登录")
    try:
        raw = await asyncio.to_thread(ls.get_instance, ak, sk, region, name)
        setting = get_setting(db, user.id, region, name, cred.id)
        password = body.password
        status, message = "unavailable", ""
        if raw.get("state") != "running" or not raw.get("public_ip"):
            message = "未执行登录测试：实例需运行并具有公网 IP"
        elif not raw.get("blueprint_id") or ls._is_windows_platform(None, raw.get("blueprint_id")) or str(raw.get("blueprint_id")).startswith("freebsd"):
            message = "未执行登录测试：当前仅支持 Linux root 密码登录"
        else:
            if password is None and setting and setting.root_password_enc:
                try:
                    password = decrypt_secret(setting.root_password_enc)
                except RuntimeError:
                    message = "未执行登录测试：平台密码无法解密，请统一填写待验证密码"
            if not message and not password:
                message = "未执行登录测试：平台未保存密码，请统一填写待验证密码"
            if not message:
                status, message = await instance_maintenance.test_login(raw["public_ip"], password)
        result = login_checks.save(db, user.id, cred.id, region, name, raw, setting, status, message)
        _log(db, user.id, "test_instance_login", region, name,
             "success" if status == "healthy" else "error" if status == "abnormal" else "partial", message)
        db.commit()
        return result
    except ls.LightsailError as exc:
        raise HTTPException(status_code=400, detail="无法读取 AWS 实例状态，登录测试未执行，请刷新后重试") from exc
    finally:
        lock.release()
