from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user
from app.models import OperationLog, User
from app.schemas import OperationLogListOut

router = APIRouter(prefix="/logs", tags=["logs"])


@router.get("/operations", response_model=OperationLogListOut)
def list_operation_logs(
    action: str | None = Query(None),
    status: str | None = Query(None),
    region: str | None = Query(None),
    target: str | None = Query(None),
    keyword: str | None = Query(None, max_length=200),
    start_time: datetime | None = Query(None),
    end_time: datetime | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OperationLogListOut:
    if start_time and end_time and start_time > end_time:
        raise HTTPException(status_code=400, detail="开始时间不能晚于结束时间")

    query = db.query(OperationLog)
    if not user.is_admin:
        query = query.filter(OperationLog.user_id == user.id)
    if action:
        query = query.filter(OperationLog.action == action)
    if status:
        query = query.filter(OperationLog.status == status)
    if region:
        query = query.filter(OperationLog.region == region)
    if target:
        query = query.filter(OperationLog.target == target)
    if start_time:
        query = query.filter(OperationLog.created_at >= start_time)
    if end_time:
        query = query.filter(OperationLog.created_at <= end_time)
    if keyword and keyword.strip():
        pattern = f"%{keyword.strip()}%"
        query = query.filter(
            or_(
                OperationLog.action.ilike(pattern),
                OperationLog.region.ilike(pattern),
                OperationLog.target.ilike(pattern),
                OperationLog.message.ilike(pattern),
            )
        )

    total = query.count()
    items = (
        query.order_by(OperationLog.created_at.desc(), OperationLog.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return OperationLogListOut(items=items, total=total, limit=limit, offset=offset)
