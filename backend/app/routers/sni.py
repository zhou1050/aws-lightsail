from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_admin
from app.models import OperationLog, SniEntry, User
from app.schemas import SniBindingUpdate, SniCnReachabilityUpdate, SniEntryCreate, SniEntryOut
from app.services import sni_library

router = APIRouter(prefix="/sni", tags=["sni"])


def _get_entry(db: Session, user_id: int, entry_id: int) -> SniEntry:
    entry = (
        db.query(SniEntry)
        .filter(SniEntry.id == entry_id, SniEntry.user_id == user_id)
        .first()
    )
    if entry is None:
        raise HTTPException(status_code=404, detail="SNI 条目不存在")
    return entry


def _public_entry(entry: SniEntry) -> SniEntryOut:
    data = {column.name: getattr(entry, column.name) for column in SniEntry.__table__.columns}
    data.update(
        automatic_ok=sni_library.automatic_checks_ok(entry),
        qualified=sni_library.is_qualified(entry),
        qualification_status=sni_library.qualification_status(entry),
    )
    return SniEntryOut.model_validate(data)


@router.get("", response_model=list[SniEntryOut])
def list_sni_entries(
    user: User = Depends(get_current_admin), db: Session = Depends(get_db)
) -> list[SniEntryOut]:
    entries = (
        db.query(SniEntry)
        .filter(SniEntry.user_id == user.id)
        .order_by(SniEntry.domain.asc())
        .all()
    )
    return [_public_entry(entry) for entry in entries]


@router.post("", response_model=SniEntryOut, status_code=status.HTTP_201_CREATED)
def create_sni_entry(
    body: SniEntryCreate,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> SniEntryOut:
    try:
        domain = sni_library.normalize_domain(body.domain)
    except sni_library.SniLibraryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    entry = SniEntry(user_id=user.id, domain=domain, note=body.note)
    db.add(entry)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="该域名已在 SNI 库中") from exc
    db.refresh(entry)
    return _public_entry(entry)


@router.delete("/{entry_id}")
def delete_sni_entry(
    entry_id: int,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> dict:
    entry = _get_entry(db, user.id, entry_id)
    if entry.bound_node_id is not None:
        raise HTTPException(status_code=409, detail="SNI 仍绑定节点，请先为该节点更换其它 SNI")
    domain = entry.domain
    db.delete(entry)
    db.add(
        OperationLog(
            user_id=user.id,
            action="delete_sni_entry",
            target=domain,
            status="success",
            message="已从 SNI 库删除",
        )
    )
    db.commit()
    return {"message": "SNI 条目已删除"}


@router.post("/{entry_id}/check", response_model=SniEntryOut)
def check_sni_entry(
    entry_id: int,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> SniEntryOut:
    entry = _get_entry(db, user.id, entry_id)
    sni_library.check_and_update_entry(entry)
    db.commit()
    db.refresh(entry)
    return _public_entry(entry)


@router.patch("/{entry_id}/cn-reachable", response_model=SniEntryOut)
def update_cn_reachability(
    entry_id: int,
    body: SniCnReachabilityUpdate,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> SniEntryOut:
    entry = _get_entry(db, user.id, entry_id)
    entry.cn_reachable = body.cn_reachable
    entry.cn_marked_at = datetime.now(timezone.utc) if body.cn_reachable is not None else None
    db.commit()
    db.refresh(entry)
    return _public_entry(entry)


@router.post("/{entry_id}/bind", response_model=SniEntryOut)
def bind_sni_entry(
    entry_id: int,
    body: SniBindingUpdate,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> SniEntryOut:
    entry = _get_entry(db, user.id, entry_id)
    try:
        result = sni_library.bind_entry_to_node(
            db,
            entry,
            node_id=body.node_id,
            node_type=body.node_type,
            takeover=body.takeover,
        )
    except sni_library.SniBindingConflict as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except sni_library.SniLibraryError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.add(
        OperationLog(
            user_id=user.id,
            action="bind_sni_entry",
            target=entry.domain,
            status="success",
            message=f"绑定 v2node/{body.node_id}; takeover={result['takeover']}",
        )
    )
    db.commit()
    db.refresh(entry)
    return _public_entry(entry)
