"""Persist manual SSH login checks independently of instance/monitor health."""
import hashlib
from datetime import datetime, timezone

from app.models import InstanceLoginCheck


def password_stamp(setting) -> str:
    return hashlib.sha256((getattr(setting, "root_password_enc", None) or "").encode()).hexdigest()


def instance_stamp(raw: dict) -> str:
    return str(raw.get("created_at") or "") + "|" + str(raw.get("blueprint_id") or "")


def save(db, user_id: int, credential_id: int, region: str, name: str, raw: dict, setting, status: str, message: str) -> dict:
    record = db.query(InstanceLoginCheck).filter_by(
        user_id=user_id, credential_id=credential_id, region=region, instance_name=name,
    ).first()
    if record is None:
        record = InstanceLoginCheck(user_id=user_id, credential_id=credential_id, region=region, instance_name=name)
        db.add(record)
    record.status = status
    record.message = message
    record.checked_ip = raw.get("public_ip")
    record.password_stamp = password_stamp(setting)
    record.instance_stamp = instance_stamp(raw)
    record.checked_at = datetime.now(timezone.utc)
    return {
        "login_status": status, "login_message": message,
        "login_checked_ip": record.checked_ip, "login_checked_at": record.checked_at,
    }


def fields(db, user_id: int, credential_id: int, raw: dict, setting) -> dict:
    record = db.query(InstanceLoginCheck).filter_by(
        user_id=user_id, credential_id=credential_id,
        region=raw["region"], instance_name=raw["name"],
    ).first()
    if record is None:
        return {}
    stale = record.checked_ip != raw.get("public_ip") or record.password_stamp != password_stamp(setting) or raw.get("state") != "running" or record.instance_stamp != instance_stamp(raw)
    checked_at = record.checked_at
    if checked_at.tzinfo is None:
        checked_at = checked_at.replace(tzinfo=timezone.utc)
    return {
        "login_status": "stale" if stale else record.status,
        "login_message": "实例 IP、密码记录或运行状态已变化，请重新测试；上次结果：" + record.message if stale else record.message,
        "login_checked_at": checked_at, "login_checked_ip": record.checked_ip,
    }
