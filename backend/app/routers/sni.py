from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_admin
from app.models import OperationLog, SniEntry, User
from app.schemas import (
    SniBatchCnReachabilityUpdate,
    SniBatchCreate,
    SniBatchIds,
    SniBatchResult,
    SniBindingUpdate,
    SniCnReachabilityUpdate,
    SniEntryCreate,
    SniEntryOut,
)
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
    qualification: Literal["qualified", "cn_unverified", "unqualified", "pending"] | None = None,
    binding: Literal["bound", "unbound"] | None = None,
    keyword: str | None = None,
    user: User = Depends(get_current_admin), db: Session = Depends(get_db)
) -> list[SniEntryOut]:
    query = db.query(SniEntry).filter(SniEntry.user_id == user.id)
    if binding == "bound":
        query = query.filter(SniEntry.bound_node_id.isnot(None))
    elif binding == "unbound":
        query = query.filter(SniEntry.bound_node_id.is_(None))
    if keyword and keyword.strip():
        # 备注里记的是地区一类的信息（台湾 / 国内 / 美国），和域名一样是用户查找的依据。
        pattern = f"%{keyword.strip()}%"
        query = query.filter(
            or_(SniEntry.domain.ilike(pattern), SniEntry.note.ilike(pattern))
        )
    entries = query.order_by(SniEntry.domain.asc()).all()
    public_entries = [_public_entry(entry) for entry in entries]
    if qualification:
        wanted = "unverified" if qualification == "pending" else qualification
        public_entries = [
            entry for entry in public_entries if entry.qualification_status == wanted
        ]
    return public_entries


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


@router.post(
    "/batch", response_model=list[SniBatchResult], response_model_exclude_none=True
)
def batch_create_sni_entries(
    body: SniBatchCreate,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> list[dict]:
    if len(body.domains) > 50:
        raise HTTPException(status_code=400, detail="单次最多添加 50 个域名")

    results: list[dict | None] = [None] * len(body.domains)
    normalized_items: list[tuple[int, str]] = []
    seen: set[str] = set()
    for index, raw_domain in enumerate(body.domains):
        try:
            domain = sni_library.normalize_domain(raw_domain)
        except sni_library.SniLibraryError as exc:
            results[index] = {
                "domain": str(raw_domain),
                "status": "invalid",
                "reason": str(exc),
            }
            continue
        if domain in seen:
            results[index] = {
                "domain": domain,
                "status": "skipped",
                "reason": "本次提交中重复",
            }
            continue
        seen.add(domain)
        normalized_items.append((index, domain))

    candidates = [domain for _, domain in normalized_items]
    existing = {
        entry.domain
        for entry in (
            db.query(SniEntry).filter(SniEntry.domain.in_(candidates)).all()
            if candidates
            else []
        )
    }
    created: list[SniEntry] = []
    for index, domain in normalized_items:
        if domain in existing:
            results[index] = {
                "domain": domain,
                "status": "skipped",
                "reason": "该域名已在 SNI 库中",
            }
            continue
        entry = SniEntry(user_id=user.id, domain=domain, note=body.note)
        db.add(entry)
        created.append(entry)
        results[index] = {
            "domain": domain,
            "status": "added",
            "reason": "已入库并提交后台检测",
        }

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="批量添加时域名发生重复，请重试") from exc
    created_ids = [entry.id for entry in created]
    if created_ids:
        background_tasks.add_task(
            sni_library.check_entries_in_background, user.id, created_ids
        )
    return [result for result in results if result is not None]


@router.post(
    "/batch/check",
    response_model=list[SniBatchResult],
    response_model_exclude_none=True,
)
def batch_check_sni_entries(
    body: SniBatchIds,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> list[dict]:
    entries = (
        db.query(SniEntry)
        .filter(SniEntry.user_id == user.id, SniEntry.id.in_(body.ids))
        .all()
    )
    entry_by_id = {entry.id: entry for entry in entries}
    results: list[dict] = []
    queued_ids: list[int] = []
    for entry_id in body.ids:
        entry = entry_by_id.get(entry_id)
        if entry is None:
            results.append(
                {"id": entry_id, "status": "failed", "reason": "SNI 条目不存在"}
            )
            continue
        for field in (
            "tls13_ok",
            "http2_ok",
            "is_redirect",
            "ocsp_stapling",
            "reachable_from_host",
            "latency_ms",
            "cert_expires_at",
            "check_error",
        ):
            setattr(entry, field, None)
        entry.last_checked_at = None
        db.add(entry)
        queued_ids.append(entry_id)
        results.append(
            {"id": entry_id, "status": "added", "reason": "已提交后台检测"}
        )
    db.commit()
    if queued_ids:
        background_tasks.add_task(
            sni_library.check_entries_in_background, user.id, queued_ids
        )
    return results


@router.patch(
    "/batch/cn-reachable",
    response_model=list[SniBatchResult],
    response_model_exclude_none=True,
)
def batch_update_cn_reachability(
    body: SniBatchCnReachabilityUpdate,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> list[dict]:
    entries = (
        db.query(SniEntry)
        .filter(SniEntry.user_id == user.id, SniEntry.id.in_(body.ids))
        .all()
    )
    entry_by_id = {entry.id: entry for entry in entries}
    marked_at = datetime.now(timezone.utc) if body.cn_reachable is not None else None
    label = (
        "未验证"
        if body.cn_reachable is None
        else "可访问" if body.cn_reachable else "不可访问"
    )
    results: list[dict] = []
    for entry_id in body.ids:
        entry = entry_by_id.get(entry_id)
        if entry is None:
            results.append(
                {"id": entry_id, "status": "failed", "reason": "SNI 条目不存在"}
            )
            continue
        entry.cn_reachable = body.cn_reachable
        entry.cn_marked_at = marked_at
        db.add(entry)
        results.append(
            {"id": entry_id, "status": "added", "reason": f"已标记为{label}"}
        )
    db.commit()
    return results


@router.post(
    "/batch/delete",
    response_model=list[SniBatchResult],
    response_model_exclude_none=True,
)
def batch_delete_sni_entries(
    body: SniBatchIds,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> list[dict]:
    results: list[dict] = []
    for entry_id in body.ids:
        try:
            entry = (
                db.query(SniEntry)
                .filter(SniEntry.id == entry_id, SniEntry.user_id == user.id)
                .first()
            )
            if entry is None:
                results.append(
                    {"id": entry_id, "status": "failed", "reason": "SNI 条目不存在"}
                )
                continue
            if entry.bound_node_id is not None:
                results.append(
                    {
                        "id": entry_id,
                        "status": "skipped",
                        "reason": "SNI 仍绑定节点，请先为该节点更换其它 SNI",
                    }
                )
                continue
            domain = entry.domain
            db.delete(entry)
            db.add(
                OperationLog(
                    user_id=user.id,
                    action="delete_sni_entry",
                    target=domain,
                    status="success",
                    message="已从 SNI 库批量删除",
                )
            )
            db.commit()
            results.append(
                {"id": entry_id, "status": "deleted", "reason": "已删除"}
            )
        except Exception as exc:  # noqa: BLE001 - one failed item must not abort the batch
            db.rollback()
            results.append({"id": entry_id, "status": "failed", "reason": str(exc)})
    return results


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
