from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user
from app.models import ConsistencyIssue, User
from app.schemas import (
    ConsistencyExpectedUpdate,
    ConsistencyIssueListOut,
    ConsistencyIssueOut,
)
from app.services.consistency import orphan_exclude_tags

router = APIRouter(prefix="/consistency", tags=["consistency"])


def _visible_query(db: Session, user: User):
    query = db.query(ConsistencyIssue)
    if not user.is_admin:
        query = query.filter(ConsistencyIssue.user_id == user.id)
    return query


@router.get("", response_model=ConsistencyIssueListOut)
def list_consistency_issues(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> ConsistencyIssueListOut:
    query = _visible_query(db, user)
    total = query.count()
    unresolved_count = query.filter(ConsistencyIssue.is_expected.is_(False)).count()
    items = query.order_by(
        ConsistencyIssue.is_expected.asc(),
        ConsistencyIssue.first_detected_at.desc(),
        ConsistencyIssue.id.desc(),
    ).all()
    return ConsistencyIssueListOut(
        items=items,
        total=total,
        unresolved_count=unresolved_count,
        orphan_exclude_tags=sorted(orphan_exclude_tags(db)),
    )


@router.post("/{issue_id}/expected", response_model=ConsistencyIssueOut)
def mark_consistency_issue_expected(
    issue_id: int,
    body: ConsistencyExpectedUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConsistencyIssueOut:
    issue = _visible_query(db, user).filter(ConsistencyIssue.id == issue_id).first()
    if issue is None:
        raise HTTPException(status_code=404, detail="一致性问题不存在")
    issue.is_expected = True
    issue.expected_note = body.note
    issue.expected_at = datetime.now(timezone.utc)
    db.add(issue)
    db.commit()
    db.refresh(issue)
    return ConsistencyIssueOut.model_validate(issue)
