from __future__ import annotations

import asyncio
import logging
import secrets
import string
from dataclasses import dataclass
from time import monotonic

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.config import get_settings
from app.deps import get_current_user
from app.models import EntryPoint, InstanceSetting, OperationLog, SniEntry, User
from app.schemas import (
    ChangeIpResponse,
    CreateInstanceResponse,
    InstanceCreate,
    InstanceCredentialsOut,
    InstanceEntryUpdate,
    InstanceOut,
    InstanceReplaceRequest,
    InstanceSettingsUpdate,
    InstanceTraffic,
    OperationResult,
    ProbeResult,
)
from app.security import decrypt_secret, encrypt_secret
from app.services import lightsail as ls
from app.services import instance_cache
from app.services import dnsmgr, node_endpoint, notifications, sni_library, xiaov2board
from app.services.ip_monitor import probe_tcp
from app.services.entry_points import add_log as add_entry_log
from app.services.entry_points import probe_target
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


@dataclass
class _AutoDeployPlan:
    deploy_config: ls.V2NodeDeployConfig
    profile: dict
    target_hostname: str | None = None
    existing_dns_entry: EntryPoint | None = None
    created_node: dict | None = None
    precreated_node_id: int | None = None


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
            detail=f"外部节点只支持监控、告警和入口池切换，不能执行 AWS {action}",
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


async def _prepare_auto_deploy_plan(
    db: Session,
    user: User,
    *,
    instance_name: str,
    blueprint_id: str,
    root_password: str,
    platform: str | None,
    startup_script: str | None,
    startup_script_mode: str,
    enable_network_tuning: bool,
    node_id: int | None = None,
    template_id: int | None = None,
    requested_hostname: str | None = None,
    profile: dict | None = None,
    agent_config: tuple[str, str] | None = None,
    tls_settings_overrides: dict | None = None,
    group_id: list[int] | None = None,
) -> _AutoDeployPlan:
    """Prepare and preflight the shared v2node unattended-deploy configuration."""
    api_host, server_token = agent_config or xiaov2board.agent_install_config()
    using_existing_node = node_id is not None
    if profile is None:
        if using_existing_node:
            profile = await asyncio.to_thread(
                xiaov2board.get_auto_deploy_node_profile, node_id
            )
        else:
            profile = await asyncio.to_thread(
                xiaov2board.get_auto_deploy_template_profile, template_id
            )

    target_hostname: str | None = None
    existing_dns_entry: EntryPoint | None = None
    # ACME (http/dns) cannot issue for a bare IP, so those profiles need a real
    # domain whose A record we point at the instance once it has a public IP.
    needs_domain = profile.get("profile") == "nginx-cover" or (
        profile.get("profile") == "direct-generic"
        and profile.get("cert_mode") in {"http", "dns"}
    )
    if needs_domain:
        if using_existing_node:
            hostname = str(profile.get("host") or "").strip()
            if not hostname:
                raise xiaov2board.Xiaov2boardError(
                    f"v2node 节点 #{node_id} 的 host 不能为空"
                )
        else:
            if not requested_hostname:
                raise dnsmgr.DnsmgrError(
                    "Nginx 掩护档必须填写目标主机名"
                    if profile.get("profile") == "nginx-cover"
                    else f"cert_mode={profile.get('cert_mode')} 需要域名签发证书，请填写目标主机名"
                )
            hostname = requested_hostname
        dns_target = await asyncio.to_thread(dnsmgr.split_fqdn, hostname)
        target_hostname = str(dns_target["host"])
        existing_dns_entry = (
            db.query(EntryPoint)
            .filter(
                EntryPoint.user_id == user.id,
                EntryPoint.host == target_hostname,
            )
            .first()
        )
        if existing_dns_entry is not None and not using_existing_node:
            raise dnsmgr.DnsmgrError(
                f"目标主机名 {target_hostname} 已被入口占用，请为实例使用独立 FQDN"
            )
        node_host = target_hostname
    else:
        if requested_hostname:
            raise xiaov2board.Xiaov2boardError(
                "目标主机名只用于 Nginx 掩护档或 cert_mode=http/dns 的直连档"
            )
        node_host = "pending"

    deploy_kwargs = {
        "profile": str(profile.get("profile") or "direct"),
        "fqdn": target_hostname,
        "cert_mode": profile.get("cert_mode"),
        "xhttp_path": profile.get("xhttp_path"),
        "cert_file": profile.get("cert_file"),
        "key_file": profile.get("key_file"),
        "listen_port": int(profile.get("listen_port") or 443),
        "transport": str(profile.get("transport") or "tcp"),
        "port_hopping": tuple(
            (int(start), int(end)) for start, end in (profile.get("port_hopping") or ())
        ),
    }
    # Validate platform, script mode and the 16KB userData limit before mutation.
    await asyncio.to_thread(
        ls.build_instance_user_data,
        root_password,
        startup_script,
        startup_script_mode,
        platform,
        blueprint_id,
        ls.V2NodeDeployConfig(
            api_host,
            int(node_id or 1),
            server_token,
            **deploy_kwargs,
        ),
        enable_network_tuning,
    )

    created_node: dict | None = None
    precreated_node_id: int | None = None
    if using_existing_node:
        deployed_node_id = int(node_id)
    else:
        template_create_kwargs = {
            "name": instance_name,
            "host": node_host,
            "require_auto_deployable": True,
        }
        if tls_settings_overrides:
            template_create_kwargs["tls_settings_overrides"] = tls_settings_overrides
        if group_id is not None:
            template_create_kwargs["group_id"] = group_id
        created_node = await asyncio.to_thread(
            xiaov2board.create_node_from_template,
            template_id,
            **template_create_kwargs,
        )
        deployed_node_id = int(created_node["id"])
        precreated_node_id = deployed_node_id

    return _AutoDeployPlan(
        deploy_config=ls.V2NodeDeployConfig(
            api_host=api_host,
            node_id=deployed_node_id,
            api_key=server_token,
            **deploy_kwargs,
        ),
        profile=profile,
        target_hostname=target_hostname,
        existing_dns_entry=existing_dns_entry,
        created_node=created_node,
        precreated_node_id=precreated_node_id,
    )


def _template_sni_entry(
    db: Session, user_id: int, entry_id: int | None
) -> SniEntry | None:
    if entry_id is None:
        return None
    entry = (
        db.query(SniEntry)
        .filter(SniEntry.id == entry_id, SniEntry.user_id == user_id)
        .first()
    )
    if entry is None:
        raise HTTPException(status_code=400, detail="所选 SNI 不存在")
    if not sni_library.is_qualified(entry):
        raise HTTPException(status_code=400, detail="所选 SNI 尚未通过合格性校验")
    if entry.bound_node_id is not None:
        raise HTTPException(
            status_code=409,
            detail=f"所选 SNI 已绑定 {entry.bound_node_type}#{entry.bound_node_id}",
        )
    return entry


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
    auto_deploy_plan: _AutoDeployPlan | None,
    enable_network_tuning: bool,
) -> dict:
    """Create the AWS instance using the shared password and optional deploy plan."""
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
        auto_deploy_plan.deploy_config if auto_deploy_plan else None,
        enable_network_tuning,
    )


async def _sync_auto_deployed_node(
    access_key: str,
    secret_key: str,
    *,
    region: str,
    instance_name: str,
    plan: _AutoDeployPlan,
    endpoint_plan: node_endpoint.EndpointPlan | None = None,
) -> tuple[dict, dict | None]:
    """Point the reused/created node endpoint at the newly created instance."""
    raw = await asyncio.to_thread(
        ls.get_instance, access_key, secret_key, region, instance_name
    )
    public_ip = raw.get("public_ip")
    if not public_ip:
        raise RuntimeError("AWS 尚未返回实例公网 IP")
    # Domain-backed profiles (Nginx cover, and direct profiles issuing an ACME
    # certificate) keep the node host as the stable domain; only the A record moves.
    # Writing the raw IP here would break certificate issuance and client configs.
    if plan.target_hostname:
        dns_result = await asyncio.to_thread(
            dnsmgr.ensure_record_points_to_ip,
            plan.target_hostname,
            public_ip,
        )
        return raw, dns_result
    if plan.profile.get("profile") == "nginx-cover":
        raise RuntimeError("Nginx 掩护档目标主机名丢失")
    if endpoint_plan is not None:
        result = await asyncio.to_thread(
            node_endpoint.apply_ip_change, endpoint_plan, public_ip
        )
        return raw, result if endpoint_plan.mode == "dns" else None
    await asyncio.to_thread(
        xiaov2board.sync_node_ip,
        "v2node",
        plan.deploy_config.node_id,
        public_ip,
    )
    return raw, None


def _build_replacement_setting(
    old_setting: InstanceSetting,
    *,
    user_id: int,
    credential_id: int,
    region: str,
    instance_name: str,
    node_id: int,
    root_password_enc: str,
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
        active_entry_id=old_setting.active_entry_id,
        entry_failover_cooldown_minutes=(old_setting.entry_failover_cooldown_minutes),
        entry_failover_max_changes_per_day=(
            old_setting.entry_failover_max_changes_per_day
        ),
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
        private_ip=raw.get("private_ip"),
        blueprint_id=raw.get("blueprint_id"),
        blueprint_name=raw.get("blueprint_name"),
        bundle_id=raw.get("bundle_id"),
        is_static_ip=bool(raw.get("is_static_ip")),
        static_ip_name=raw.get("static_ip_name"),
        created_at=raw.get("created_at"),
        traffic=InstanceTraffic(**traffic) if traffic else None,
        monthly_limit_gb=setting.monthly_limit_gb if setting else None,
        auto_stop_on_limit=effective_auto_stop(user, setting),
        note=setting.note if setting else None,
        credential_id=credential_id,
        account_label=account_label,
        root_password_saved=bool(setting and getattr(setting, "root_password_enc", None)),
        monitor_enabled=bool(setting.monitor_enabled) if setting else False,
        monitor_port=int(setting.monitor_port or 443) if setting else 443,
        monitor_failure_threshold=int(setting.monitor_failure_threshold or 3) if setting else 3,
        monitor_cooldown_minutes=int(setting.monitor_cooldown_minutes or 360) if setting else 360,
        entry_failover_cooldown_minutes=(
            int(setting.entry_failover_cooldown_minutes or 10) if setting else 10
        ),
        entry_failover_max_changes_per_day=(
            int(setting.entry_failover_max_changes_per_day or 12) if setting else 12
        ),
        entry_last_failover_at=setting.entry_last_failover_at if setting else None,
        auto_change_ip=bool(setting.auto_change_ip) if setting else False,
        monitor_status=setting.monitor_status if setting else "disabled",
        monitor_failures=int(setting.monitor_failures or 0) if setting else 0,
        monitor_last_checked_at=setting.monitor_last_checked_at if setting else None,
        monitor_last_change_at=setting.monitor_last_change_at if setting else None,
        monitor_message=setting.monitor_message if setting else None,
        xiaov2board_node_id=setting.xiaov2board_node_id if setting else None,
        xiaov2board_node_type=setting.xiaov2board_node_type if setting else None,
        active_entry_id=setting.active_entry_id if setting else None,
        active_entry=setting.active_entry if setting else None,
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


@router.post("", response_model=CreateInstanceResponse)
async def create_instance(
    body: InstanceCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CreateInstanceResponse:
    ak, sk, cred = _keys(user, body.credential_id)
    if body.xiaov2board_template_id and (
        body.xiaov2board_node_id or body.xiaov2board_node_type
    ):
        raise HTTPException(status_code=400, detail="现有节点绑定和模板创建只能选择一种")
    has_panel_linkage = bool(
        body.xiaov2board_node_id or body.xiaov2board_template_id
    )
    if has_panel_linkage and not user.is_admin:
        raise HTTPException(status_code=403, detail="只有管理员可以绑定或创建 Xiaov2board 节点")
    if has_panel_linkage and not body.allocate_static_ip:
        raise HTTPException(status_code=400, detail="节点联动时必须同时分配静态 IP")
    if body.auto_change_ip and not body.monitor_enabled:
        raise HTTPException(status_code=400, detail="开启自动换 IP 前必须先开启定时探测")
    if body.auto_change_ip and not has_panel_linkage:
        raise HTTPException(status_code=400, detail="双信号自动换 IP 要求绑定节点或选择节点模板")
    if body.auto_deploy_v2node and not (
        body.xiaov2board_template_id or body.xiaov2board_node_id
    ):
        raise HTTPException(status_code=400, detail="自动部署 v2node 前必须选择节点模板或现有节点")
    if (
        body.auto_deploy_v2node
        and body.xiaov2board_node_id
        and body.xiaov2board_node_type != "v2node"
    ):
        raise HTTPException(status_code=400, detail="自动部署只支持现有 v2node 节点")
    template_context: dict | None = None
    selected_template_sni: SniEntry | None = None
    template_tls_overrides: dict[str, str] | None = None
    template_hostname: str | None = None
    if body.xiaov2board_template_id:
        try:
            template_context = await asyncio.to_thread(
                xiaov2board.get_template_launch_context,
                body.xiaov2board_template_id,
                require_auto_deployable=body.auto_deploy_v2node,
            )
        except xiaov2board.Xiaov2boardError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        requirements = template_context["requirements"]
        if requirements["needs_domain"]:
            if not body.target_hostname:
                raise HTTPException(
                    status_code=400,
                    detail=f"cert_mode={requirements['cert_mode']} 的模板需要填写实例域名",
                )
            try:
                dns_target = await asyncio.to_thread(
                    dnsmgr.split_fqdn, body.target_hostname
                )
            except dnsmgr.DnsmgrError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            template_hostname = str(dns_target["host"])
            template_tls_overrides = {"server_name": template_hostname}
            # ensure_record_points_to_ip repoints an existing record; a new node must
            # never silently take over a hostname that is already in use.
            try:
                existing_records = await asyncio.to_thread(
                    dnsmgr.existing_a_records, template_hostname, dns_target
                )
            except dnsmgr.DnsmgrError as exc:
                raise HTTPException(
                    status_code=400, detail=f"读取 dnsmgr 解析记录失败: {exc}"
                ) from exc
            if existing_records and not body.confirm_dns_overwrite:
                values = "、".join(
                    dnsmgr.record_value_text(record) or "未知" for record in existing_records
                )
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"子域名 {template_hostname} 已有 A 记录指向 {values}，"
                        "如确认改指向新实例请勾选确认"
                    ),
                )
        elif body.target_hostname:
            raise HTTPException(
                status_code=400,
                detail="所选模板不需要实例域名",
            )

        selected_template_sni = _template_sni_entry(
            db, user.id, body.xiaov2board_sni_id
        )
        if requirements["needs_reality_sni"] and selected_template_sni is None:
            raise HTTPException(
                status_code=400,
                detail="所选 REALITY 模板开通时必须选择一个未占用的合格 SNI",
            )
        if not requirements["needs_reality_sni"] and selected_template_sni is not None:
            raise HTTPException(status_code=400, detail="所选模板不需要 SNI")
        if selected_template_sni is not None:
            template_tls_overrides = {
                "dest": selected_template_sni.domain,
                "server_name": selected_template_sni.domain,
            }
    elif body.xiaov2board_sni_id:
        raise HTTPException(status_code=400, detail="只有从 REALITY 模板创建时才能选择 SNI")
    bound_setting = _validate_unique_node_binding(
        db,
        user.id,
        body.xiaov2board_node_type,
        body.xiaov2board_node_id,
        takeover_bound_node=body.takeover_bound_node,
    )
    root_password = body.password or _generate_instance_password()
    root_password_enc = encrypt_secret(root_password)
    lock = instance_operation_lock(user.id, cred.id, body.region, body.instance_name)
    if not lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="该实例正在执行其他操作，请稍后")
    precreated_node_id: int | None = None
    created_node: dict | None = None
    v2node_deploy: ls.V2NodeDeployConfig | None = None
    auto_deploy_profile: dict | None = None
    target_hostname: str | None = None
    existing_dns_entry: EntryPoint | None = None
    auto_deploy_plan: _AutoDeployPlan | None = None
    try:
        if body.auto_deploy_v2node:
            try:
                auto_deploy_plan = await _prepare_auto_deploy_plan(
                    db,
                    user,
                    instance_name=body.instance_name,
                    blueprint_id=body.blueprint_id,
                    root_password=root_password,
                    platform=body.platform,
                    startup_script=body.startup_script,
                    startup_script_mode=body.startup_script_mode,
                    enable_network_tuning=body.enable_network_tuning,
                    node_id=body.xiaov2board_node_id,
                    template_id=body.xiaov2board_template_id,
                    requested_hostname=template_hostname or body.target_hostname,
                    profile=(template_context or {}).get("profile"),
                    tls_settings_overrides=template_tls_overrides,
                    group_id=body.group_id,
                )
                v2node_deploy = auto_deploy_plan.deploy_config
                auto_deploy_profile = auto_deploy_plan.profile
                target_hostname = auto_deploy_plan.target_hostname
                existing_dns_entry = auto_deploy_plan.existing_dns_entry
                created_node = auto_deploy_plan.created_node
                precreated_node_id = auto_deploy_plan.precreated_node_id
            except (
                dnsmgr.DnsmgrError,
                xiaov2board.Xiaov2boardError,
                ls.LightsailError,
            ) as exc:
                raise HTTPException(
                    status_code=400, detail=f"无法准备 v2node 自动部署: {exc}"
                ) from exc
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
            startup_script=body.startup_script,
            startup_script_mode=body.startup_script_mode,
            auto_deploy_plan=auto_deploy_plan,
            enable_network_tuning=body.enable_network_tuning,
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
        panel_message = ""
        takeover_message = ""
        if body.auto_deploy_v2node and v2node_deploy is not None:
            deployed_node_id = v2node_deploy.node_id
            setting.xiaov2board_node_id = deployed_node_id
            setting.xiaov2board_node_type = "v2node"
            try:
                if auto_deploy_plan is None:
                    raise RuntimeError("v2node 自动部署配置丢失")
                raw, dns_result = await _sync_auto_deployed_node(
                    ak,
                    sk,
                    region=body.region,
                    instance_name=body.instance_name,
                    plan=auto_deploy_plan,
                )
                if selected_template_sni is not None and created_node is not None:
                    sni_library.bind_entry_to_node(
                        db,
                        selected_template_sni,
                        node_id=int(created_node["id"]),
                        node_type="v2node",
                        takeover=False,
                    )
                    db.add(
                        OperationLog(
                            user_id=user.id,
                            action="bind_sni_entry",
                            target=selected_template_sni.domain,
                            status="success",
                            message=f"模板开通时绑定 v2node/{created_node['id']}",
                        )
                    )
                if auto_deploy_profile and auto_deploy_profile.get("profile") == "nginx-cover":
                    if not target_hostname or dns_result is None:
                        raise RuntimeError("Nginx 掩护档目标主机名丢失")
                    entry = existing_dns_entry
                    if entry is None:
                        entry = EntryPoint(
                            user_id=user.id,
                            name=f"{body.instance_name} DNS 入口",
                            host=target_hostname,
                            service_port=int((created_node or {}).get("port") or 443),
                            probe_port=443,
                            management_mode="dns",
                            dnsmgr_domain_id=int(dns_result["domain_id"]),
                            dnsmgr_record_id=str(dns_result["record_id"]),
                            note="Nginx 掩护档自动创建；面板 host 保持域名不变",
                            status="propagating",
                        )
                    else:
                        entry.dnsmgr_domain_id = int(dns_result["domain_id"])
                        entry.dnsmgr_record_id = str(dns_result["record_id"])
                        entry.status = "propagating"
                    db.add(entry)
                    db.flush()
                    setting.active_entry_id = entry.id
                    panel_message = (
                        "，已注入 v2node/Nginx 自动部署脚本并更新 DNS；"
                        "等待下一轮探测确认生效"
                    )
                else:
                    panel_message = "，已注入 v2node 自动部署脚本并同步节点公网 IP"
            except Exception as exc:  # noqa: BLE001
                setting.monitor_status = "error"
                if auto_deploy_profile and auto_deploy_profile.get("profile") == "nginx-cover":
                    setting.auto_change_ip = False
                    failure_target = "DNS 更新"
                else:
                    failure_target = "节点 IP 同步"
                deployment_subject = (
                    "现有 v2node 已绑定"
                    if body.xiaov2board_node_id
                    else "v2node 已创建"
                )
                setting.monitor_message = (
                    f"{deployment_subject}并注入部署脚本，但{failure_target}失败: {exc}"
                )
                panel_message = f"，v2node 已安排自动部署，但{failure_target}失败: {exc}"
                logger.warning(
                    "实例 %s 已创建并注入 v2node，但%s失败: %s",
                    body.instance_name,
                    failure_target,
                    exc,
                )
        elif body.xiaov2board_template_id:
            try:
                raw = await asyncio.to_thread(
                    ls.get_instance, ak, sk, body.region, body.instance_name
                )
                public_ip = raw.get("public_ip")
                if not public_ip:
                    raise RuntimeError("AWS 尚未返回实例公网 IP")
                node_host = public_ip
                if template_hostname:
                    await asyncio.to_thread(
                        dnsmgr.ensure_record_points_to_ip,
                        template_hostname,
                        public_ip,
                    )
                    node_host = template_hostname
                template_create_kwargs = {
                    "name": body.instance_name,
                    "host": node_host,
                }
                if template_tls_overrides:
                    template_create_kwargs["tls_settings_overrides"] = template_tls_overrides
                if body.group_id is not None:
                    template_create_kwargs["group_id"] = body.group_id
                created_node = await asyncio.to_thread(
                    xiaov2board.create_node_from_template,
                    body.xiaov2board_template_id,
                    **template_create_kwargs,
                )
                if selected_template_sni is not None:
                    sni_library.bind_entry_to_node(
                        db,
                        selected_template_sni,
                        node_id=int(created_node["id"]),
                        node_type="v2node",
                        takeover=False,
                    )
                    db.add(
                        OperationLog(
                            user_id=user.id,
                            action="bind_sni_entry",
                            target=selected_template_sni.domain,
                            status="success",
                            message=f"模板开通时绑定 v2node/{created_node['id']}",
                        )
                    )
                setting.xiaov2board_node_id = int(created_node["id"])
                setting.xiaov2board_node_type = "v2node"
                panel_message = "，已从模板创建并绑定面板节点"
            except Exception as exc:  # noqa: BLE001
                setting.monitor_status = "error"
                setting.auto_change_ip = False
                setting.monitor_message = f"实例已创建，但模板节点创建或绑定失败: {exc}"
                panel_message = f"，模板节点创建或绑定失败，实例本身不受影响: {exc}"
                logger.warning(
                    "实例 %s 已创建，但从模板创建面板节点失败: %s",
                    body.instance_name,
                    exc,
                )
        elif body.xiaov2board_node_id and body.xiaov2board_node_type:
            try:
                raw = await asyncio.to_thread(
                    ls.get_instance, ak, sk, body.region, body.instance_name
                )
                public_ip = raw.get("public_ip")
                if not public_ip:
                    raise RuntimeError("AWS 尚未返回实例公网 IP")
                await asyncio.to_thread(
                    xiaov2board.sync_node_ip,
                    body.xiaov2board_node_type,
                    body.xiaov2board_node_id,
                    public_ip,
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
            "success",
            f"{result.get('message')} (credential=#{cred.id})",
        )
        db.commit()
        instance_cache.drop((user.id, cred.id))
        return CreateInstanceResponse(
            name=result["name"],
            region=result["region"],
            credential_id=cred.id,
            static_ip_name=result.get("static_ip_name"),
            message=(result.get("message") or "已提交") + panel_message + takeover_message,
        )
    except ls.LightsailError as exc:
        if precreated_node_id is not None:
            try:
                await asyncio.to_thread(
                    xiaov2board.delete_node, "v2node", precreated_node_id
                )
            except Exception as cleanup_exc:  # noqa: BLE001
                logger.warning(
                    "AWS 创建失败后清理预建 v2node#%s 失败: %s",
                    precreated_node_id,
                    cleanup_exc,
                )
        _log(db, user.id, "create_instance", body.region, body.instance_name, "error", exc.message)
        db.commit()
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
            profile = await asyncio.to_thread(
                xiaov2board.get_auto_deploy_node_profile, node_id
            )
            agent_config = xiaov2board.agent_install_config()
            root_password = _generate_instance_password()
            root_password_enc = encrypt_secret(root_password)
            auto_deploy_plan = await _prepare_auto_deploy_plan(
                db,
                user,
                instance_name=body.new_instance_name,
                blueprint_id=blueprint_id,
                root_password=root_password,
                platform=None,
                startup_script=None,
                startup_script_mode="once",
                enable_network_tuning=body.enable_network_tuning,
                node_id=node_id,
                profile=profile,
                agent_config=agent_config,
            )
            endpoint_plan = None
            if not auto_deploy_plan.target_hostname:
                # The reused node may still use a domain host (e.g. self-signed or
                # REALITY behind a name); plan its A record move before creating anything.
                endpoint_plan = await asyncio.to_thread(
                    node_endpoint.plan_ip_change, "v2node", node_id, old_ip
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
                startup_script=None,
                startup_script_mode="once",
                auto_deploy_plan=auto_deploy_plan,
                enable_network_tuning=body.enable_network_tuning,
            )
            new_created = True
            panel_change_attempted = True
            new_raw, _dns_result = await _sync_auto_deployed_node(
                ak,
                sk,
                region=target_region,
                instance_name=body.new_instance_name,
                plan=auto_deploy_plan,
                endpoint_plan=endpoint_plan,
            )
            new_ip = str(new_raw.get("public_ip") or "").strip()

            new_setting = _build_replacement_setting(
                old_setting,
                user_id=user.id,
                credential_id=cred.id,
                region=target_region,
                instance_name=body.new_instance_name,
                node_id=node_id,
                root_password_enc=root_password_enc,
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
                    if auto_deploy_plan.target_hostname:
                        # Domain-backed node: roll the A record back, never the host.
                        await asyncio.to_thread(
                            dnsmgr.ensure_record_points_to_ip,
                            auto_deploy_plan.target_hostname,
                            old_ip,
                        )
                    elif auto_deploy_plan.profile.get("profile") == "nginx-cover":
                        raise RuntimeError("Nginx 掩护档目标主机名丢失")
                    elif endpoint_plan is not None:
                        await asyncio.to_thread(
                            node_endpoint.rollback_ip_change, endpoint_plan, old_ip
                        )
                    else:
                        await asyncio.to_thread(
                            xiaov2board.sync_node_ip,
                            "v2node",
                            node_id,
                            old_ip,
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
                    sni_library.release_bindings_for_node(
                        db,
                        setting.xiaov2board_node_type,
                        setting.xiaov2board_node_id,
                        "节点已随实例删除",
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
            await asyncio.to_thread(
                xiaov2board.sync_node_ip, requested_type, requested_id, public_ip
            )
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
        "entry_failover_cooldown_minutes",
        "entry_failover_max_changes_per_day",
        "auto_change_ip",
        "xiaov2board_node_id",
        "xiaov2board_node_type",
    ):
        if field in body.model_fields_set:
            setattr(setting, field, getattr(body, field))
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
            entry_failover_cooldown_minutes=int(
                setting.entry_failover_cooldown_minutes or 10
            ),
            entry_failover_max_changes_per_day=int(
                setting.entry_failover_max_changes_per_day or 12
            ),
            entry_last_failover_at=setting.entry_last_failover_at,
            auto_change_ip=bool(setting.auto_change_ip),
            monitor_status=setting.monitor_status or "disabled",
            monitor_failures=int(setting.monitor_failures or 0),
            monitor_last_checked_at=setting.monitor_last_checked_at,
            monitor_last_change_at=setting.monitor_last_change_at,
            monitor_message=setting.monitor_message,
            xiaov2board_node_id=setting.xiaov2board_node_id,
            xiaov2board_node_type=setting.xiaov2board_node_type,
            active_entry_id=setting.active_entry_id,
            active_entry=setting.active_entry,
        )


@router.patch("/{region}/{name}/entry", response_model=InstanceOut)
async def update_instance_entry(
    region: str,
    name: str,
    body: InstanceEntryUpdate,
    credential_id: int | None = Query(None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InstanceOut:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="只有管理员可以切换面板入口")
    ak, sk, cred = _keys(user, credential_id)
    setting = get_setting(db, user.id, region, name, cred.id)
    if not setting or not setting.xiaov2board_node_id or not setting.xiaov2board_node_type:
        raise HTTPException(status_code=400, detail="请先为实例绑定 Xiaov2board 节点")

    has_entry = "entry_id" in body.model_fields_set and body.entry_id is not None
    has_manual = bool(body.manual_host or body.manual_port)
    is_unbind = body.model_fields_set == {"entry_id"} and body.entry_id is None
    if sum((has_entry, has_manual, is_unbind)) != 1:
        raise HTTPException(
            status_code=400,
            detail="请选择一个入口，或同时填写 manual_host/manual_port；传 entry_id:null 可恢复实例入口",
        )
    if has_manual and (not body.manual_host or not body.manual_port):
        raise HTTPException(status_code=400, detail="manual_host 和 manual_port 必须同时填写")

    # The bound node's protocol decides the probe semantics for every switch target.
    udp_node = await _node_uses_udp(
        setting.xiaov2board_node_type, setting.xiaov2board_node_id
    )
    target_entry: EntryPoint | None = None
    if has_entry:
        target_entry = (
            db.query(EntryPoint)
            .filter(EntryPoint.id == body.entry_id, EntryPoint.user_id == user.id)
            .first()
        )
        if not target_entry:
            raise HTTPException(status_code=404, detail="入口不存在")
        result = await asyncio.to_thread(
            probe_target,
            target_entry.host,
            target_entry.probe_port or target_entry.service_port,
            refused_is_reachable=udp_node,
        )
        # 探测结果独立落库；目标不可达时保证不会调用面板保存接口。
        target_entry.status = "healthy" if result["reachable"] else "unhealthy"
        target_entry.last_probe_at = result["checked_at"]
        add_entry_log(
            db,
            target_entry.id,
            "dns_resolve",
            "info" if result["dns_ok"] else "error",
            result["dns_summary"],
        )
        add_entry_log(
            db,
            target_entry.id,
            "tcping",
            "info" if result["reachable"] else "warn",
            result["message"],
        )
        db.commit()
        if not result["reachable"]:
            raise HTTPException(status_code=400, detail=f"目标入口不可达: {result['message']}")
        target_host = target_entry.host
        target_port = target_entry.service_port
    elif has_manual:
        target_host = body.manual_host or ""
        target_port = int(body.manual_port or 0)
        result = await asyncio.to_thread(
            probe_target, target_host, target_port, refused_is_reachable=udp_node
        )
        if not result["reachable"]:
            raise HTTPException(status_code=400, detail=f"手动入口不可达: {result['message']}")
    else:
        try:
            raw = await asyncio.to_thread(ls.get_instance, ak, sk, region, name)
        except ls.LightsailError as exc:
            raise HTTPException(status_code=400, detail=exc.message) from exc
        target_host = raw.get("public_ip") or ""
        target_port = int(setting.monitor_port or 443)
        if not target_host:
            raise HTTPException(status_code=400, detail="实例没有公网 IP")
        result = await asyncio.to_thread(
            probe_target, target_host, target_port, refused_is_reachable=udp_node
        )
        if not result["reachable"]:
            raise HTTPException(status_code=400, detail=f"实例入口不可达: {result['message']}")

    try:
        panel_nodes = await asyncio.to_thread(xiaov2board.list_nodes)
        old_target = xiaov2board.get_node_status_from_nodes(
            panel_nodes,
            setting.xiaov2board_node_type,
            setting.xiaov2board_node_id,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"读取面板节点失败: {exc}") from exc
    try:
        await asyncio.to_thread(
            xiaov2board.sync_node_ip,
            setting.xiaov2board_node_type,
            setting.xiaov2board_node_id,
            target_host,
            target_port,
        )
    except Exception as exc:  # noqa: BLE001
        if old_target.get("host") and old_target.get("port"):
            try:
                await asyncio.to_thread(
                    xiaov2board.sync_node_ip,
                    setting.xiaov2board_node_type,
                    setting.xiaov2board_node_id,
                    old_target["host"],
                    old_target["port"],
                )
            except Exception:  # noqa: BLE001
                logger.exception("入口同步失败后恢复原面板地址也失败")
        raise HTTPException(status_code=400, detail=f"面板入口同步失败: {exc}") from exc

    if has_manual:
        target_entry = (
            db.query(EntryPoint)
            .filter(
                EntryPoint.user_id == user.id,
                EntryPoint.host == target_host,
                EntryPoint.service_port == target_port,
            )
            .first()
        )
        if not target_entry:
            target_entry = EntryPoint(
                user_id=user.id,
                name=f"手动 {target_host}:{target_port}",
                host=target_host,
                service_port=target_port,
                status="healthy",
                last_probe_at=result["checked_at"],
                note="由实例详情页手动入口自动保存",
            )
            db.add(target_entry)
            db.flush()
            add_entry_log(
                db,
                target_entry.id,
                "entry_added",
                "info",
                f"由 {region}/{name} 手动切换创建入口",
            )
            add_entry_log(db, target_entry.id, "tcping", "info", result["message"])
        else:
            target_entry.status = "healthy"
            target_entry.last_probe_at = result["checked_at"]
            add_entry_log(db, target_entry.id, "tcping", "info", result["message"])

    old_entry_id = setting.active_entry_id
    setting.active_entry_id = target_entry.id if target_entry else None
    setting.monitor_failures = 0
    setting.monitor_status = "healthy"
    setting.monitor_message = f"当前入口已切换为 {target_host}:{target_port}"
    db.add(setting)
    _log(
        db,
        user.id,
        "set_entry",
        region,
        name,
        "success",
        f"entry {old_entry_id or 'instance'} -> {setting.active_entry_id or 'instance'} ({target_host}:{target_port})",
    )
    db.commit()
    raw = await asyncio.to_thread(ls.get_instance, ak, sk, region, name)
    return _to_out(db, user, raw, cred.id, cred.account_label)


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
