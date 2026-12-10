"""Last observed public IP, strictly for display while AWS has no current IP."""
import logging
from datetime import datetime, timezone
from ipaddress import ip_address

from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.exc import SQLAlchemyError
from app.database import SessionLocal
from app.models import InstanceKnownIp, InstanceLoginCheck
from app.services.login_checks import instance_stamp


def remember(db, user_id: int, credential_id: int, raw: dict) -> None:
    address = raw.get("public_ip")
    if not address or not raw.get("created_at"):
        return
    try:
        ip_address(address)
    except ValueError:
        return
    values = dict(user_id=user_id, credential_id=credential_id, region=raw["region"],
                  instance_name=raw["name"], instance_stamp=instance_stamp(raw), public_ip=address,
                  seen_at=raw.get("_ip_observed_at") or datetime.now(timezone.utc))
    stmt = insert(InstanceKnownIp).values(**values)
    db.execute(stmt.on_conflict_do_update(
        index_elements=["user_id", "credential_id", "region", "instance_name"],
        set_={k: values[k] for k in ("instance_stamp", "public_ip", "seen_at")},
        where=InstanceKnownIp.seen_at <= stmt.excluded.seen_at,
    ))


def _utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def fields(db, user_id: int, credential_id: int, raw: dict) -> dict:
    # Never replace raw.public_ip: SSH, monitoring and AWS mutations need live IPs.
    if not raw.get("created_at"):
        return {}
    scope = dict(user_id=user_id, credential_id=credential_id, region=raw["region"], instance_name=raw["name"])
    record = db.query(InstanceKnownIp).filter_by(**scope).first()
    if record and record.instance_stamp == instance_stamp(raw):
        return {"last_known_public_ip": record.public_ip, "last_known_ip_seen_at": _utc(record.seen_at)}
    # Existing installations may already have an authenticated login observation
    # from before this feature. Reuse it only for the very same instance lifetime.
    check = db.query(InstanceLoginCheck).filter_by(**scope).first()
    if check and check.instance_stamp == instance_stamp(raw) and check.checked_ip:
        return {"last_known_public_ip": check.checked_ip, "last_known_ip_seen_at": _utc(check.checked_at)}
    return {}


def persist_observations(user_id: int, credential_id: int, items: list[dict]) -> None:
    """Best-effort worker write; never join this work from a display GET."""
    observations = [raw for raw in items if raw.get("public_ip") and raw.get("created_at")]
    if not observations:
        return
    try:
        with SessionLocal() as db:
            for raw in observations:
                remember(db, user_id, credential_id, raw)
            db.commit()
    except SQLAlchemyError:
        logging.getLogger(__name__).warning("历史 IP 后台保存暂缓，将在后续采集时更新（credential=#%s）", credential_id)
