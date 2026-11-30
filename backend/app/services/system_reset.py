"""Clean replacement and optional static IP migration; never deletes or stops instances."""
import time

from app.services import lightsail as ls


def validate_target(ak: str, sk: str, region: str, blueprint_id: str, bundle_id: str) -> str:
    blueprints = ls.get_blueprints(ak, sk, region)
    blueprint = next((b for b in blueprints if b["blueprint_id"] == blueprint_id and b.get("is_active")), None)
    if blueprint_id.lower().startswith("freebsd"):
        raise ls.LightsailError("当前密码初始化脚本不支持 FreeBSD，请选择 Linux 或 Windows")
    if not blueprint or blueprint.get("type") != "os":
        raise ls.LightsailError("请选择当前可用的纯操作系统镜像")
    platform = blueprint.get("platform")
    if platform not in {"LINUX_UNIX", "WINDOWS"}:
        raise ls.LightsailError("该系统平台暂不支持重置")
    bundles = ls.get_bundles(ak, sk, region)
    bundle = next((b for b in bundles if b["bundle_id"] == bundle_id and b.get("is_active")), None)
    if not bundle or platform not in bundle.get("supported_platforms", []):
        raise ls.LightsailError("所选套餐不支持目标系统，请重新选择套餐")
    return platform


def _read_ip(client, sip: str) -> dict:
    return client.get_static_ip(staticIpName=sip)["staticIp"]


def _wait_attachment(client, sip: str, target: str | None) -> dict:
    for _ in range(15):
        raw = _read_ip(client, sip)
        if (raw.get("attachedTo") or None) == target and bool(raw.get("isAttached")) == bool(target):
            return raw
        time.sleep(2)
    raise ls.LightsailError("AWS 静态 IP 绑定状态未在预期时间确认")


def move_static_ip(ak: str, sk: str, region: str, sip: str, old_name: str, new_name: str, expected_ip: str) -> None:
    client = ls.make_client(ak, sk, region)
    try:
        raw = _read_ip(client, sip)
    except Exception as exc:
        raise ls.LightsailError("新实例已创建，但无法核对原静态 IP，未开始迁移。请刷新后核对，勿重复重置。") from exc
    if raw.get("attachedTo") != old_name or raw.get("ipAddress") != expected_ip:
        raise ls.LightsailError("原静态 IP 归属已变化，已停止迁移，请刷新实例核对")
    try:
        client.detach_static_ip(staticIpName=sip)
        _wait_attachment(client, sip, None)
        client.attach_static_ip(staticIpName=sip, instanceName=new_name)
        final = _wait_attachment(client, sip, new_name)
        if final.get("ipAddress") != expected_ip:
            raise ls.LightsailError("静态 IP 地址核对不一致")
    except Exception as exc:
        # Reconcile an attach timeout before attempting any rollback.
        try:
            current = _read_ip(client, sip)
            if current.get("attachedTo") == new_name and current.get("ipAddress") == expected_ip:
                return
            if current.get("attachedTo") not in {None, "", old_name, new_name}:
                raise ls.LightsailError("静态 IP 已绑定到其他实例")
            if current.get("attachedTo") == new_name:
                client.detach_static_ip(staticIpName=sip)
                _wait_attachment(client, sip, None)
            if current.get("attachedTo") != old_name:
                client.attach_static_ip(staticIpName=sip, instanceName=old_name)
            _wait_attachment(client, sip, old_name)
        except Exception as rollback_error:
            raise ls.LightsailError(
                "新实例已创建，但静态 IP 迁移结果及恢复未确认。请到 AWS 核对该静态 IP 归属，勿重复重置。",
                code="ResetIpUnknown",
            ) from rollback_error
        raise ls.LightsailError(
            "新实例已创建，静态 IP 迁移失败，已核实原 IP 仍绑定原实例。请检查后再处理，勿重复重置。",
            code="ResetIpRestored",
        ) from exc
