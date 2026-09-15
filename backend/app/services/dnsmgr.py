"""Signed dnsmgr API client used only as a DNS record actuator."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
from sqlalchemy.exc import SQLAlchemyError

from app.database import SessionLocal
from app.models import DnsmgrConfig
from app.security import decrypt_secret


class DnsmgrError(RuntimeError):
    pass


@dataclass(frozen=True)
class RuntimeConfig:
    enabled: bool
    base_url: str
    uid: int
    apikey: str = field(repr=False)

    @property
    def configured(self) -> bool:
        return (
            self.enabled
            and bool(self.base_url.strip())
            and self.uid > 0
            and bool(self.apikey.strip())
        )


def runtime_config() -> RuntimeConfig:
    db = SessionLocal()
    try:
        row = db.query(DnsmgrConfig).filter(DnsmgrConfig.id == 1).first()
    except SQLAlchemyError as exc:
        raise DnsmgrError(f"读取 dnsmgr 配置失败: {exc}") from exc
    finally:
        db.close()
    if row is None:
        return RuntimeConfig(False, "", 0, "")
    try:
        apikey = decrypt_secret(row.apikey_enc)
    except RuntimeError as exc:
        raise DnsmgrError(f"dnsmgr API Key 解密失败: {exc}") from exc
    return RuntimeConfig(bool(row.enabled), row.base_url.rstrip("/"), int(row.uid), apikey)


def is_configured() -> bool:
    try:
        return runtime_config().configured
    except DnsmgrError:
        return False


def _signed_body(config: RuntimeConfig) -> dict[str, str | int]:
    timestamp = str(int(time.time()))
    sign = hashlib.md5(  # noqa: S324 - required by dnsmgr's fixed API protocol
        f"{config.uid}{timestamp}{config.apikey}".encode()
    ).hexdigest()
    # The API key is deliberately absent: dnsmgr accepts only uid/timestamp/sign.
    return {"uid": config.uid, "timestamp": timestamp, "sign": sign}


def _post(path: str, fields: dict[str, Any] | None = None) -> Any:
    config = runtime_config()
    if not config.configured:
        raise DnsmgrError("dnsmgr 尚未启用或配置不完整")
    payload: dict[str, Any] = _signed_body(config)
    payload.update(fields or {})
    url = f"{config.base_url}/api/{path.lstrip('/')}"
    try:
        with httpx.Client(timeout=20) as client:
            response = client.post(url, data=payload)
    except httpx.HTTPError as exc:
        raise DnsmgrError(f"dnsmgr 请求失败: {exc}") from exc

    try:
        body = response.json()
    except (ValueError, TypeError) as exc:
        detail = response.text.strip()
        raise DnsmgrError(
            f"dnsmgr 返回了无法解析的响应"
            f"{f': {detail[:2000]}' if detail else ''}"
        ) from exc

    if isinstance(body, dict) and "code" in body and str(body.get("code")) != "0":
        # Authentication and business failures use the same JSON envelope, even on HTTP 200.
        raise DnsmgrError(str(body.get("msg") or f"业务错误 code={body.get('code')}"))
    if response.status_code >= 400:
        detail = body.get("msg") if isinstance(body, dict) else None
        raise DnsmgrError(str(detail or f"HTTP {response.status_code}"))
    return body


def list_domains() -> list[dict[str, Any]]:
    body = _post("domain", {"offset": 0, "limit": 1000})
    if not isinstance(body, dict) or not isinstance(body.get("rows"), list):
        raise DnsmgrError("dnsmgr 域名列表响应格式不正确")
    return [row for row in body["rows"] if isinstance(row, dict)]


def list_records(domain_id: int) -> list[dict[str, Any]]:
    if int(domain_id) < 1:
        raise DnsmgrError("dnsmgr 域名 ID 必须是正整数")
    body = _post(f"record/data/{int(domain_id)}", {"offset": 0, "limit": 1000})
    if isinstance(body, list):
        rows = body
    elif isinstance(body, dict) and isinstance(body.get("rows"), list):
        rows = body["rows"]
    elif isinstance(body, dict) and isinstance(body.get("data"), list):
        rows = body["data"]
    else:
        raise DnsmgrError("dnsmgr 解析记录列表响应格式不正确")
    return [row for row in rows if isinstance(row, dict)]


def _record_by_id(domain_id: int, record_id: str | int) -> dict[str, Any]:
    wanted = str(record_id)
    for record in list_records(domain_id):
        if str(record.get("RecordId")) == wanted:
            return record
    raise DnsmgrError(f"找不到 dnsmgr 解析记录 {record_id}")


def _fqdn(domain_name: str, record_name: str) -> str:
    domain = domain_name.strip().rstrip(".")
    name = record_name.strip().rstrip(".")
    if not domain:
        raise DnsmgrError("dnsmgr 域名名称为空")
    if name in {"", "@"}:
        return domain
    if name == domain or name.endswith(f".{domain}"):
        return name
    return f"{name}.{domain}"


def _normalized_hostname(value: str) -> str:
    try:
        hostname = value.strip().rstrip(".").encode("idna").decode("ascii").lower()
    except (AttributeError, UnicodeError) as exc:
        raise DnsmgrError("目标主机名格式不正确") from exc
    if not hostname or len(hostname) > 253:
        raise DnsmgrError("目标主机名格式不正确")
    labels = hostname.split(".")
    if len(labels) < 2 or any(
        not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
        for label in labels
    ):
        raise DnsmgrError("目标主机名必须是有效的 FQDN，不能含通配符或不安全字符")
    return hostname


def split_fqdn(fqdn: str) -> dict[str, Any]:
    """Resolve an FQDN to the longest matching managed domain and record name."""
    target = _normalized_hostname(fqdn)
    matches: list[tuple[int, str, dict[str, Any]]] = []
    for row in list_domains():
        try:
            domain_id = int(row.get("id") or 0)
            domain_name = _normalized_hostname(str(row.get("name") or ""))
        except (TypeError, ValueError, DnsmgrError):
            continue
        if domain_id > 0 and (target == domain_name or target.endswith(f".{domain_name}")):
            matches.append((domain_id, domain_name, row))
    if not matches:
        raise DnsmgrError(f"目标主机名 {target} 不属于 dnsmgr 已管理的任何域名")
    domain_id, domain_name, _row = max(matches, key=lambda item: len(item[1]))
    record_name = "@" if target == domain_name else target[: -(len(domain_name) + 1)]
    return {
        "domain_id": domain_id,
        "domain_name": domain_name,
        "record_name": record_name,
        "host": target,
    }


def add_record(domain_id: int, record_name: str, new_ip: str) -> dict[str, Any]:
    try:
        normalized_ip = str(ipaddress.IPv4Address(new_ip.strip()))
    except (ipaddress.AddressValueError, AttributeError) as exc:
        raise DnsmgrError("DNS 记录目标必须是有效的 IPv4 地址") from exc
    name = str(record_name or "").strip()
    if not name:
        raise DnsmgrError("dnsmgr 记录名不能为空")
    body = _post(
        f"record/add/{int(domain_id)}",
        {
            "name": name,
            "type": "A",
            "value": normalized_ip,
            "line": "default",
            "ttl": 600,
        },
    )
    return {
        "domain_id": int(domain_id),
        "record_name": name,
        "new_value": normalized_ip,
        "message": body.get("msg") if isinstance(body, dict) else "",
    }


def _matching_a_records(
    domain_name: str, records: list[dict[str, Any]], fqdn: str
) -> list[dict[str, Any]]:
    return [
        record
        for record in records
        if str(record.get("Type") or "").upper() == "A"
        and _fqdn(domain_name, str(record.get("Name") or "")).lower() == fqdn
    ]


def existing_a_records(
    fqdn: str, binding: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Read-only lookup of managed A records already using this FQDN."""
    target = binding or split_fqdn(fqdn)
    records = list_records(int(target["domain_id"]))
    return _matching_a_records(target["domain_name"], records, target["host"])


def record_value_text(record: dict[str, Any]) -> str:
    value = record.get("Value")
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    return str(value or "")


def ensure_record_points_to_ip(fqdn: str, new_ip: str) -> dict[str, Any]:
    """Update an existing managed A record, or add it and return its binding."""
    binding = split_fqdn(fqdn)
    domain_id = int(binding["domain_id"])
    records = list_records(domain_id)
    matches = _matching_a_records(binding["domain_name"], records, binding["host"])
    if len(matches) > 1:
        raise DnsmgrError(f"目标主机名 {binding['host']} 存在多条 A 记录，无法安全选择")
    if matches:
        record_id = matches[0].get("RecordId")
        if record_id in {None, ""}:
            raise DnsmgrError("dnsmgr 解析记录缺少 RecordId")
        result = update_record(domain_id, record_id, new_ip)
        return {**binding, **result, "created": False}

    add_record(domain_id, binding["record_name"], new_ip)
    # The add endpoint does not reliably return the new RecordId, so locate it again.
    created = _matching_a_records(
        binding["domain_name"], list_records(domain_id), binding["host"]
    )
    if len(created) != 1 or created[0].get("RecordId") in {None, ""}:
        raise DnsmgrError("A 记录已提交新增，但无法唯一识别新记录 ID")
    return {
        **binding,
        "record_id": str(created[0]["RecordId"]),
        "old_value": "",
        "new_value": str(ipaddress.IPv4Address(new_ip.strip())),
        "created": True,
    }


def resolve_binding(domain_id: int, record_id: str | int) -> dict[str, Any]:
    domain = next(
        (row for row in list_domains() if int(row.get("id") or 0) == int(domain_id)),
        None,
    )
    if domain is None:
        raise DnsmgrError(f"找不到 dnsmgr 域名 {domain_id}")
    record = _record_by_id(domain_id, record_id)
    if str(record.get("Type") or "").upper() != "A":
        raise DnsmgrError("DNS 托管入口只能绑定 A 记录")
    return {
        "domain_id": int(domain_id),
        "domain_name": str(domain.get("name") or ""),
        "record_id": str(record.get("RecordId")),
        "record_name": str(record.get("Name") or ""),
        "record_type": "A",
        "record_value": record.get("Value"),
        "host": _fqdn(str(domain.get("name") or ""), str(record.get("Name") or "")),
    }


def update_record(domain_id: int, record_id: str | int, new_ip: str) -> dict[str, Any]:
    try:
        normalized_ip = str(ipaddress.IPv4Address(new_ip.strip()))
    except (ipaddress.AddressValueError, AttributeError) as exc:
        raise DnsmgrError("DNS 记录目标必须是有效的 IPv4 地址") from exc

    record = _record_by_id(domain_id, record_id)
    if str(record.get("Type") or "").upper() != "A":
        raise DnsmgrError("DNS 托管入口只能更新 A 记录")
    old_value = record.get("Value")
    if isinstance(old_value, list):
        old_value = old_value[0] if old_value else ""
    required = {
        "recordid": str(record.get("RecordId") or ""),
        "name": str(record.get("Name") or ""),
        "type": "A",
        "value": normalized_ip,
    }
    if not required["recordid"] or not required["name"]:
        raise DnsmgrError("dnsmgr 解析记录缺少 RecordId 或 Name")
    payload: dict[str, Any] = {
        **required,
        "line": record.get("Line") if record.get("Line") is not None else "",
        "ttl": record.get("TTL") if record.get("TTL") is not None else 600,
        "mx": record.get("MX") if record.get("MX") is not None else 1,
        "weight": record.get("Weight") if record.get("Weight") is not None else 0,
        "remark": record.get("Remark") if record.get("Remark") is not None else "",
        "recordinfo": json.dumps(record, ensure_ascii=False, separators=(",", ":")),
    }
    body = _post(f"record/update/{int(domain_id)}", payload)
    return {
        "domain_id": int(domain_id),
        "record_id": str(record_id),
        "old_value": str(old_value or ""),
        "new_value": normalized_ip,
        "message": body.get("msg") if isinstance(body, dict) else "",
    }
