import asyncio

import asyncssh

from app.services import lightsail as ls
from app.services.remote_exec import CONNECT_TIMEOUT_SECONDS, RemoteExecError


def open_ports(access_key: str, secret_key: str, region: str, name: str) -> None:
    client = ls.make_client(access_key, secret_key, region)
    error = ls._open_ports_with_retry(client, name)
    if error:
        raise ls.LightsailError(error)
    status = check_ports(access_key, secret_key, region, name)
    if not status["all_open"]:
        raise ls.LightsailError("防火墙读回规则未完整放行全部协议和 IPv4/IPv6，请检查 AWS 控制台")


def summarize_ports(rules: list[dict]) -> dict:
    full_rules = [
        rule for rule in rules
        if rule.get("protocol") in {"-1", "all"}
        and rule.get("fromPort") == 0
        and rule.get("toPort") == 65535
        and rule.get("state") == "open"
    ]
    ipv4 = any("0.0.0.0/0" in (rule.get("cidrs") or []) for rule in full_rules)
    ipv6 = any("::/0" in (rule.get("ipv6Cidrs") or []) for rule in full_rules)
    return {"all_open": ipv4 and ipv6, "ipv4_all_open": ipv4, "ipv6_all_open": ipv6}


def check_ports(access_key: str, secret_key: str, region: str, name: str) -> dict:
    from datetime import datetime, timezone

    client = ls.make_client(access_key, secret_key, region)
    try:
        rules = client.get_instance_port_states(instanceName=name).get("portStates") or []
    except Exception as exc:
        ls._raise_from_aws(exc)
        raise
    return {**summarize_ports(rules), "checked_at": datetime.now(timezone.utc)}


def temporary_access(access_key: str, secret_key: str, region: str, name: str) -> dict:
    client = ls.make_client(access_key, secret_key, region)
    try:
        return client.get_instance_access_details(
            instanceName=name, protocol="ssh"
        )["accessDetails"]
    except Exception as exc:
        raise RemoteExecError("无法获取 AWS 临时 SSH 密钥，请检查 lightsail:GetInstanceAccessDetails 权限，或填写当前 root 密码") from exc


async def change_password(
    host: str, new_password: str, *, current_password: str | None, access: dict | None
) -> bool:
    options = {
        "host": host,
        "known_hosts": None,
        "agent_path": None,
        "connect_timeout": CONNECT_TIMEOUT_SECONDS,
        "login_timeout": CONNECT_TIMEOUT_SECONDS,
    }
    try:
        if current_password:
            options.update(username="root", password=current_password, client_keys=None)
        else:
            if not access or not access.get("privateKey") or not access.get("certKey"):
                raise RemoteExecError("AWS 未返回可用的临时 SSH 密钥，请填写当前 root 密码")
            key = asyncssh.import_private_key(access["privateKey"])
            cert = asyncssh.import_certificate(access["certKey"])
            options.update(username=access["username"], client_keys=[(key, cert)])
        conn = await asyncio.wait_for(asyncssh.connect(**options), 20)
        script = ls.build_password_user_data(new_password).replace("set +e", "set -e")
        script = script.replace("99-custom-password-auth.conf", "00-nodekeeper-password-auth.conf")
        async with conn:
            command = "bash -s" if current_password or options["username"] == "root" else "sudo -n bash -s"
            result = await conn.run(command, input=script, timeout=45, check=False)
        if result.exit_status != 0:
            raise RemoteExecError("密码修改未完整执行，密码可能已变更，请用刚输入的新密码核对登录后重试")
    except RemoteExecError:
        raise
    except asyncssh.PermissionDenied as exc:
        raise RemoteExecError("SSH 登录失败，请检查当前 root 密码，或清空该字段使用 AWS 临时密钥") from exc
    except (asyncssh.Error, OSError, ValueError, asyncio.TimeoutError) as exc:
        raise RemoteExecError("SSH 操作未确认完成，请检查 22 端口和登录方式；如已提交，请用新密码核对后重试") from exc

    return await verify_password(host, new_password)


async def verify_password(host: str, password: str) -> bool:
    status, _ = await test_login(host, password)
    return status == "healthy"


async def test_login(host: str, password: str) -> tuple[str, str]:
    """Only authenticate and disconnect; never execute a command."""
    try:
        connection = await asyncio.wait_for(asyncssh.connect(
            host, username="root", password=password, known_hosts=None,
            client_keys=None, agent_path=None, connect_timeout=10, login_timeout=10,
        ), 20)
        async with connection:
            return "healthy", "SSH root 密码登录成功"
    except asyncssh.PermissionDenied:
        return "abnormal", "密码认证失败，或该实例禁止 root 密码登录"
    except asyncio.TimeoutError:
        return "abnormal", "SSH 登录超时，请检查 22 端口、防火墙和网络"
    except ConnectionRefusedError:
        return "abnormal", "SSH 22 端口拒绝连接，请检查 SSH 服务"
    except (asyncssh.Error, OSError):
        return "abnormal", "SSH 连接失败，请检查网络、22 端口及 SSH 配置"
    except ValueError:
        return "unavailable", "登录参数无法用于 SSH 测试，请核对密码记录"
