"""Versioned maintenance preview and read-only preflight."""
import asyncio
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.asset_models import Asset, AssetDetails
from app.database import get_db
from app.deps import get_current_admin
from app.health_models import HealthMaintenance
from app.komari_models import KomariBinding
from app.models import User, utcnow
from app.routers import server_ops
from app.services import server_ops as ssh
from app.services.operation_locks import instance_operation_lock

router = APIRouter(prefix="/maintenance", tags=["maintenance"])
TEMPLATE_VERSION = 1
CHECKS = {
    "clock_sync": "timedatectl show -p NTPSynchronized --value",
    "disk_available": """output=$(LC_ALL=C df -Pk / /var/log) || exit 1; printf '%s\\n' "$output" | awk 'NR>1 {if (n==0 || $4<m) m=$4; n++} END{if(n) print m}'""",
    "memory_available": "awk '/^MemAvailable:/ {print $2}' /proc/meminfo",
    "bbr": "sysctl -n net.ipv4.tcp_congestion_control",
    "packages": "if command -v dpkg >/dev/null; then dpkg --audit; else exit 1; fi",
    "journal_bytes": """total=0; found=no; for dir in /var/log/journal /run/log/journal; do
        if test -d "$dir"; then
            output=$(du -sb "$dir") || exit 1
            size=$(printf '%s\\n' "$output" | awk 'NR==1 {print $1}')
            case "$size" in ''|*[!0-9]*) exit 1;; esac
            total=$((total + size)); found=yes
        fi
    done; test "$found" = yes && printf '%s\\n' "$total" """,
    "logrotate_rotations": """test -r /etc/logrotate.conf && awk '$1=="rotate" && $2 ~ /^[0-9]+$/ {v=$2} END{if(v!="")print v}' /etc/logrotate.conf""",
    "logrotate": "test -r /etc/logrotate.conf && printf yes",
}


def numeric(value):
    return int(value) if value and value.isascii() and value.isdecimal() and len(value) <= 16 else None


def summarize(values):
    disk = numeric(values["disk_available"])
    return dict(clock_sync={"yes": True, "no": False}.get(values["clock_sync"]),
                disk_available_kib=disk, disk_low=None if disk is None else disk < 1024**2,
                memory_available_kib=numeric(values["memory_available"]),
                bbr=None if not values["bbr"] else values["bbr"] == "bbr",
                package_audit_clean=None if values["packages"] is None else not values["packages"],
                journal_bytes=numeric(values["journal_bytes"]),
                logrotate_rotations=numeric(values["logrotate_rotations"]),
                logrotate_readable=True if values["logrotate"] == "yes" else None)


def asset_signals(db, user_id, setting):
    asset = db.scalar(select(Asset).where(Asset.user_id == user_id, Asset.setting_id == setting.id,
                                          Asset.setting_created_at == setting.created_at))
    if not asset:
        return None, None, None
    window = db.get(HealthMaintenance, asset.id)
    details = db.get(AssetDetails, asset.id)
    expires = (details.expires_on - utcnow().date()).days if details and details.expires_on else None
    return db.get(KomariBinding, asset.id) is not None, expires, window


@router.get("/{profile_id}/preview")
def preview(profile_id: int, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    _, setting = server_ops.owned(db, user.id, profile_id)
    monitor, expires, window = asset_signals(db, user.id, setting)
    return {"version": TEMPLATE_VERSION, "checks": list(CHECKS), "monitor_bound": monitor,
            "days_until_expiry": expires, "maintenance_until": window.until if window else None,
            "policy": {"journal_days": 14, "logrotate_rotations": 14, "logrotate_period": "daily"}}


async def collect(conn):
    async def check(command):
        try:
            code, value = await ssh.read(conn, command)
            return value if code == 0 else None
        except TimeoutError:
            return None

    return summarize(dict(zip(CHECKS, await asyncio.gather(*(check(cmd) for cmd in CHECKS.values())))))


def run_job(db, user, profile_id):
    try:
        profile, setting = server_ops.owned(db, user.id, profile_id)
    except HTTPException as exc:
        if exc.status_code == 404:
            return "failed", "target_missing", None, False
        raise
    lock = instance_operation_lock(user.id, setting.credential_id or 0, setting.region, setting.instance_name)
    if not lock.acquire(blocking=False):
        return "failed", "busy", None, True
    try:
        monitor, expires, _ = asset_signals(db, user.id, setting)
        try:
            options = server_ops.connection_options(db, user, profile, setting)
            db.rollback()

            async def run():
                async with asyncio.timeout(50), ssh.connect(*options) as conn:
                    return await collect(conn)

            result = asyncio.run(run())
        except (TimeoutError, ssh.remote_exec.RemoteExecError):
            return "failed", "maintenance_unavailable", None, True
        result.update(template_version=TEMPLATE_VERSION, monitor_bound=monitor, days_until_expiry=expires)
        return "succeeded", None, {key: value for key, value in result.items() if value is not None}, False
    finally:
        lock.release()
