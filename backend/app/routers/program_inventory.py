"""Authenticated access to program metadata and revisions."""
import asyncio
import json
from datetime import timezone

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.deps import get_current_admin
from app.models import User, utcnow
from app.program_models import ProgramRevision
from app.routers import server_ops
from app.services import program_inventory, server_ops as ssh
from app.services.operation_locks import instance_operation_lock

router = APIRouter(prefix="/program-inventory", tags=["program-inventory"])


def revisions(db, user, setting):
    return select(ProgramRevision).where(
        ProgramRevision.user_id == user.id, ProgramRevision.setting_id == setting.id,
        ProgramRevision.setting_created_at == setting.created_at,
    ).order_by(ProgramRevision.id.desc())


def scan_job(db, user, profile_id):
    if not get_settings().program_scan_enabled:
        return "failed", "scan_disabled", None, False
    profile, setting = server_ops.owned(db, user.id, profile_id)
    lock = instance_operation_lock(user.id, setting.credential_id or 0, setting.region, setting.instance_name)
    if not lock.acquire(blocking=False):
        return "failed", "busy", None, True
    try:
        options = server_ops.connection_options(db, user, profile, setting)
        tls_configured = bool(json.loads(profile.tls_json or "[]"))
        previous_diagnosis = json.loads(profile.summary_json or "{}")
        certificates = [{"port": item.get("port"), "status": item.get("status"), "expires_at": item.get("expires_at")}
                        for item in previous_diagnosis.get("certificates", []) if isinstance(item, dict)]
        existing = db.scalar(revisions(db, user, setting).limit(1))
        old = existing.metadata_json if existing else None
        identity = (user.id, setting.id, setting.created_at)
        db.rollback()

        async def collect():
            async with asyncio.timeout(55):
                async with ssh.connect(*options) as conn:
                    return await program_inventory.scan(conn)

        try:
            data = asyncio.run(collect())
        except (TimeoutError, ssh.remote_exec.RemoteExecError):
            return "failed", "program_scan_failed", None, True
        data["certificate"] = "configured" if tls_configured else "not_configured"
        if not data["system"]:
            return "failed", "program_scan_unavailable", None, True
        data["certificates"] = certificates if tls_configured else []
        if data != old:
            db.add(ProgramRevision(user_id=identity[0], setting_id=identity[1],
                                   setting_created_at=identity[2], metadata_json=data))
        else:
            # Successful identical scans refresh evidence without another revision.
            existing.observed_at = utcnow()
        db.commit()
        return "succeeded", None, {"services": len(data["services"])}, False
    finally:
        lock.release()


@router.get("/{profile_id}")
def inventory(profile_id: int, response: Response, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    profile, setting = server_ops.owned(db, user.id, profile_id)
    rows = db.scalars(revisions(db, user, setting).limit(21)).all()
    history = []
    for index, row in enumerate(rows[:20]):
        current = row.metadata_json
        previous = rows[index + 1].metadata_json if index + 1 < len(rows) else {}
        history.append(dict(id=row.id, observed_at=row.observed_at.replace(tzinfo=timezone.utc),
                            metadata=current, changes={key: {"before": previous.get(key), "after": current.get(key)}
                                                      for key in current.keys() | previous.keys()
                                                      if current.get(key) != previous.get(key)}))
    return {"profile_id": profile.id, "history": history}
