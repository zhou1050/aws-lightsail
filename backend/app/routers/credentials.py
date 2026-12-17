from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_admin, get_current_user
from app.models import AwsCredential, OperationLog, User
from app.schemas import (
    AccountPlanUpgradeRequest,
    QuotaIncreaseRequest,
    QuotaCaseCloseRequest,
    QuotaCaseMessageRequest,
    CredentialCreate,
    CredentialItem,
    CredentialOut,
    CredentialUpdate,
)
from app.security import decrypt_secret, encrypt_secret, mask_access_key
from app.services import account_plan, account_regions, billing, billing_snapshots, quota_requests, lightsail as ls
from app.services.operation_locks import instance_operation_lock

router = APIRouter(prefix="/credentials", tags=["credentials"])


def _remaining_vcpu(cred: AwsCredential) -> float | None:
    if cred.vcpu_quota is None or cred.used_vcpu is None:
        return None
    try:
        return max(0.0, float(cred.vcpu_quota) - float(cred.used_vcpu))
    except (TypeError, ValueError):
        return None


def _item(cred: AwsCredential) -> CredentialItem:
    try:
        ak = decrypt_secret(cred.access_key_id_enc)
        masked = mask_access_key(ak)
    except Exception:  # noqa: BLE001
        masked = "****"
    return CredentialItem(
        id=cred.id,
        access_key_masked=masked,
        account_label=cred.account_label,
        is_default=bool(cred.is_default),
        last_validated_at=cred.last_validated_at,
        created_at=cred.created_at,
        vcpu_quota=cred.vcpu_quota,
        vcpu_tier=cred.vcpu_tier,
        static_ip_quota=cred.static_ip_quota,
        used_vcpu=cred.used_vcpu,
        used_instance_count=cred.used_instance_count,
        remaining_vcpu=_remaining_vcpu(cred),
        quota_region=cred.quota_region,
        quota_message=cred.quota_message,
        quota_checked_at=cred.quota_checked_at,
    )


def _apply_quota_to_cred(cred: AwsCredential, ak: str, sk: str, region: str = "us-east-1") -> None:
    """查询并写回 Lightsail 配额字段（失败不抛，写入 message）。"""
    info = ls.get_lightsail_account_quotas(ak, sk, region=region, include_usage=True)
    cred.vcpu_quota = info.get("vcpu_quota")
    cred.vcpu_tier = info.get("vcpu_tier")
    cred.static_ip_quota = info.get("static_ip_quota")
    cred.used_vcpu = info.get("used_vcpu")
    cred.used_instance_count = info.get("used_instance_count")
    cred.quota_region = info.get("region") or region
    msg = info.get("message")
    if info.get("error") and not msg:
        msg = f"配额查询失败: {info['error']}"
    cred.quota_message = msg
    cred.quota_checked_at = datetime.now(timezone.utc)


def _list_out(user: User) -> CredentialOut:
    items = [_item(c) for c in sorted(user.credentials, key=lambda x: (not x.is_default, x.id))]
    default = next((i for i in items if i.is_default), items[0] if items else None)
    return CredentialOut(
        has_credentials=bool(items),
        items=items,
        id=default.id if default else None,
        access_key_masked=default.access_key_masked if default else None,
        account_label=default.account_label if default else None,
        last_validated_at=default.last_validated_at if default else None,
    )


def _clear_other_defaults(db: Session, user_id: int, keep_id: int | None = None) -> None:
    q = db.query(AwsCredential).filter(AwsCredential.user_id == user_id)
    if keep_id is not None:
        q = q.filter(AwsCredential.id != keep_id)
    for c in q.all():
        if c.is_default:
            c.is_default = False
            db.add(c)


@router.get("", response_model=CredentialOut)
def list_credentials(user: User = Depends(get_current_user)) -> CredentialOut:
    return _list_out(user)


@router.post("", response_model=CredentialOut, status_code=201)
def create_credential(
    body: CredentialCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CredentialOut:
    ak = body.access_key_id.strip()
    sk = body.secret_access_key.strip()
    try:
        ls.validate_credentials(ak, sk)
    except ls.LightsailError as exc:
        raise HTTPException(status_code=400, detail=f"AWS 凭证校验失败: {exc.message}")

    now = datetime.now(timezone.utc)
    make_default = body.is_default or not user.credentials
    if make_default:
        _clear_other_defaults(db, user.id)

    cred = AwsCredential(
        user_id=user.id,
        access_key_id_enc=encrypt_secret(ak),
        secret_access_key_enc=encrypt_secret(sk),
        account_label=body.account_label,
        is_default=make_default,
        last_validated_at=now,
    )
    _apply_quota_to_cred(cred, ak, sk)
    db.add(cred)
    db.add(
        OperationLog(
            user_id=user.id,
            action="add_credentials",
            status="success",
            message=body.account_label or mask_access_key(body.access_key_id.strip()),
        )
    )
    db.commit()
    db.refresh(user)
    return _list_out(user)


@router.put("/{credential_id}", response_model=CredentialOut)
def update_credential(
    credential_id: int,
    body: CredentialUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CredentialOut:
    cred = (
        db.query(AwsCredential)
        .filter(AwsCredential.id == credential_id, AwsCredential.user_id == user.id)
        .first()
    )
    if not cred:
        raise HTTPException(status_code=404, detail="凭证不存在")

    # 若更新密钥则校验
    if body.access_key_id or body.secret_access_key:
        try:
            old_ak = decrypt_secret(cred.access_key_id_enc)
            old_sk = decrypt_secret(cred.secret_access_key_enc)
        except Exception:  # noqa: BLE001
            old_ak, old_sk = "", ""
        ak = (body.access_key_id or old_ak).strip()
        sk = (body.secret_access_key or old_sk).strip()
        try:
            ls.validate_credentials(ak, sk)
        except ls.LightsailError as exc:
            raise HTTPException(status_code=400, detail=f"AWS 凭证校验失败: {exc.message}")
        if body.access_key_id:
            cred.access_key_id_enc = encrypt_secret(body.access_key_id.strip())
        if body.secret_access_key:
            cred.secret_access_key_enc = encrypt_secret(body.secret_access_key.strip())
        cred.last_validated_at = datetime.now(timezone.utc)
        _apply_quota_to_cred(cred, ak, sk)

    if body.account_label is not None:
        cred.account_label = body.account_label
    if body.is_default is True:
        _clear_other_defaults(db, user.id, keep_id=cred.id)
        cred.is_default = True
    elif body.is_default is False and cred.is_default:
        # 不允许没有任何默认：若取消，自动把另一组设为默认
        cred.is_default = False
        other = (
            db.query(AwsCredential)
            .filter(AwsCredential.user_id == user.id, AwsCredential.id != cred.id)
            .order_by(AwsCredential.id.asc())
            .first()
        )
        if other:
            other.is_default = True
            db.add(other)
        else:
            cred.is_default = True

    db.add(cred)
    db.commit()
    db.refresh(user)
    return _list_out(user)


@router.post("/{credential_id}/default", response_model=CredentialOut)
def set_default(
    credential_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CredentialOut:
    cred = (
        db.query(AwsCredential)
        .filter(AwsCredential.id == credential_id, AwsCredential.user_id == user.id)
        .first()
    )
    if not cred:
        raise HTTPException(status_code=404, detail="凭证不存在")
    _clear_other_defaults(db, user.id, keep_id=cred.id)
    cred.is_default = True
    db.add(cred)
    db.commit()
    db.refresh(user)
    return _list_out(user)


@router.post("/{credential_id}/validate", response_model=CredentialItem)
def validate_one(
    credential_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CredentialItem:
    cred = (
        db.query(AwsCredential)
        .filter(AwsCredential.id == credential_id, AwsCredential.user_id == user.id)
        .first()
    )
    if not cred:
        raise HTTPException(status_code=404, detail="凭证不存在")
    try:
        ak = decrypt_secret(cred.access_key_id_enc)
        sk = decrypt_secret(cred.secret_access_key_enc)
        ls.validate_credentials(ak, sk)
    except ls.LightsailError as exc:
        raise HTTPException(status_code=400, detail=f"校验失败: {exc.message}")
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc))
    cred.last_validated_at = datetime.now(timezone.utc)
    _apply_quota_to_cred(cred, ak, sk)
    db.add(cred)
    db.commit()
    db.refresh(cred)
    return _item(cred)


def _owned_credential(db: Session, user: User, credential_id: int):
    cred = db.query(AwsCredential).filter_by(id=credential_id, user_id=user.id).first()
    if cred is None:
        raise HTTPException(status_code=404, detail="凭证不存在")
    try:
        return cred, decrypt_secret(cred.access_key_id_enc), decrypt_secret(cred.secret_access_key_enc)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail="无法解密 AWS 凭证") from exc


@router.get("/{credential_id}/plan")
def get_account_plan(
    credential_id: int,
    response: Response,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    _, ak, sk = _owned_credential(db, user, credential_id)
    response.headers["Cache-Control"] = "no-store"
    try:
        return {"plan": account_plan.get_plan(ak, sk)}
    except ls.LightsailError as exc:
        raise HTTPException(status_code=403 if exc.code == "AccessDenied" else 400, detail=exc.message) from exc


@router.post("/{credential_id}/plan/upgrade")
def upgrade_account_plan(
    credential_id: int,
    body: AccountPlanUpgradeRequest,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> dict:
    if not body.confirm_paid:
        raise HTTPException(status_code=400, detail="请先确认升级为付费计划及其计费影响")
    _, ak, sk = _owned_credential(db, user, credential_id)
    lock = instance_operation_lock(user.id, credential_id, "aws-account", "plan")
    if not lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="该凭证的账户计划正在更新，请稍后刷新")
    try:
        result = account_plan.upgrade(ak, sk)
        db.add(OperationLog(
            user_id=user.id, action="upgrade_account_plan",
            status="success", message=f"{result['message']} (credential=#{credential_id})",
        ))
        db.commit()
        return result
    except ls.LightsailError as exc:
        db.add(OperationLog(
            user_id=user.id, action="upgrade_account_plan",
            status="error", message=f"{exc.message} (credential=#{credential_id})",
        ))
        db.commit()
        raise HTTPException(status_code=403 if exc.code == "AccessDenied" else 400, detail=exc.message) from exc
    finally:
        lock.release()


@router.get("/{credential_id}/regions")
def list_account_regions(
    credential_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    _, ak, sk = _owned_credential(db, user, credential_id)
    try:
        return account_regions.list_regions(ak, sk)
    except ls.LightsailError as exc:
        raise HTTPException(status_code=403 if exc.code == "AccessDenied" else 400, detail=exc.message) from exc


@router.post("/{credential_id}/regions/{region}/enable")
def enable_account_region(
    credential_id: int,
    region: str,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> dict:
    _, ak, sk = _owned_credential(db, user, credential_id)
    try:
        result = account_regions.enable_region(ak, sk, region)
        db.add(OperationLog(
            user_id=user.id, action="enable_region", region=region,
            status="success", message=f"{result['message']} (credential=#{credential_id})",
        ))
        db.commit()
        return result
    except ls.LightsailError as exc:
        db.add(OperationLog(
            user_id=user.id, action="enable_region", region=region,
            status="error", message=f"{exc.message} (credential=#{credential_id})",
        ))
        db.commit()
        raise HTTPException(status_code=403 if exc.code == "AccessDenied" else 400, detail=exc.message) from exc


@router.post("/{credential_id}/billing")
def query_billing(
    credential_id: int,
    response: Response,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    cred, ak, sk = _owned_credential(db, user, credential_id)
    response.headers["Cache-Control"] = "no-store"
    cached = billing_snapshots.read(db, user.id, cred)
    if billing_snapshots.recent(cached):
        return cached
    lock = instance_operation_lock(user.id, credential_id, "aws-account", "billing")
    if not lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="正在查询该账户账单，请勿重复提交")
    try:
        result = billing.query_credits(ak, sk, include_costs=True)
        billing_snapshots.save(db, user.id, cred, result)
        db.commit()
        return result
    finally:
        lock.release()


@router.post("/{credential_id}/quotas", response_model=CredentialItem)
def refresh_quotas(
    credential_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CredentialItem:
    """检测该账号 Lightsail 配额（vCPU 档位如 5V/8V/32V，以及静态 IP 等）。"""
    cred = (
        db.query(AwsCredential)
        .filter(AwsCredential.id == credential_id, AwsCredential.user_id == user.id)
        .first()
    )
    if not cred:
        raise HTTPException(status_code=404, detail="凭证不存在")
    try:
        ak = decrypt_secret(cred.access_key_id_enc)
        sk = decrypt_secret(cred.secret_access_key_enc)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"解密凭证失败: {exc}")
    _apply_quota_to_cred(cred, ak, sk)
    db.add(cred)
    db.add(
        OperationLog(
            user_id=user.id,
            action="refresh_quotas",
            status="success" if cred.vcpu_quota is not None else "partial",
            message=cred.quota_message or cred.vcpu_tier or f"credential #{credential_id}",
        )
    )
    db.commit()
    db.refresh(cred)
    return _item(cred)


@router.delete("/{credential_id}")
def delete_credential(
    credential_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    cred = (
        db.query(AwsCredential)
        .filter(AwsCredential.id == credential_id, AwsCredential.user_id == user.id)
        .first()
    )
    if not cred:
        raise HTTPException(status_code=404, detail="凭证不存在")
    was_default = cred.is_default
    db.delete(cred)
    db.flush()
    if was_default:
        other = (
            db.query(AwsCredential)
            .filter(AwsCredential.user_id == user.id)
            .order_by(AwsCredential.id.asc())
            .first()
        )
        if other:
            other.is_default = True
            db.add(other)
    db.add(
        OperationLog(
            user_id=user.id,
            action="delete_credentials",
            status="success",
            message=f"deleted credential #{credential_id}",
        )
    )
    db.commit()
    return {"message": "已删除凭证"}


# ---- 兼容旧接口：PUT /credentials 作为「新增或更新默认」----
@router.put("", response_model=CredentialOut)
def put_compat(
    body: CredentialCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CredentialOut:
    """兼容：若无凭证则新增；若有默认凭证则更新默认那一组。"""
    ak = body.access_key_id.strip()
    sk = body.secret_access_key.strip()
    try:
        ls.validate_credentials(ak, sk)
    except ls.LightsailError as exc:
        raise HTTPException(status_code=400, detail=f"AWS 凭证校验失败: {exc.message}")

    now = datetime.now(timezone.utc)
    default = user.default_credential
    if default is None:
        cred = AwsCredential(
            user_id=user.id,
            access_key_id_enc=encrypt_secret(ak),
            secret_access_key_enc=encrypt_secret(sk),
            account_label=body.account_label,
            is_default=True,
            last_validated_at=now,
        )
        _apply_quota_to_cred(cred, ak, sk)
        db.add(cred)
        action = "add_credentials"
    else:
        default.access_key_id_enc = encrypt_secret(ak)
        default.secret_access_key_enc = encrypt_secret(sk)
        if body.account_label is not None:
            default.account_label = body.account_label
        default.last_validated_at = now
        _apply_quota_to_cred(default, ak, sk)
        db.add(default)
        action = "update_credentials"
    db.add(
        OperationLog(
            user_id=user.id,
            action=action,
            status="success",
            message=body.account_label or mask_access_key(body.access_key_id.strip()),
        )
    )
    db.commit()
    db.refresh(user)
    return _list_out(user)


@router.get("/{credential_id}/quota-requests")
def list_quota_requests(
    credential_id: int, region: str, response: Response,
    user: User = Depends(get_current_admin), db: Session = Depends(get_db),
) -> dict:
    _, ak, sk = _owned_credential(db, user, credential_id)
    response.headers["Cache-Control"] = "no-store"
    try:
        return quota_requests.overview(ak, sk, region)
    except ls.LightsailError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc


@router.post("/{credential_id}/quota-requests")
def submit_quota_request(
    credential_id: int, body: QuotaIncreaseRequest,
    user: User = Depends(get_current_admin), db: Session = Depends(get_db),
) -> dict:
    if not body.confirm_submit:
        raise HTTPException(status_code=400, detail="请确认向 AWS 提交配额提升申请")
    _, ak, sk = _owned_credential(db, user, credential_id)
    lock = instance_operation_lock(user.id, credential_id, body.region, "quota-" + body.quota_code)
    if not lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="正在提交该配额的申请，请稍后刷新记录")
    try:
        result = quota_requests.submit(ak, sk, body.region, body.quota_code, body.desired_value)
        db.add(OperationLog(
            user_id=user.id, action="request_quota_increase", region=body.region,
            target=result["request_id"], status="success",
            message=f"配额申请 {result['status']} (credential=#{credential_id})",
        ))
        db.commit()
        return result
    except ls.LightsailError as exc:
        db.add(OperationLog(
            user_id=user.id, action="request_quota_increase", region=body.region,
            status="error", message=f"{exc.message} (credential=#{credential_id})",
        ))
        db.commit()
        raise HTTPException(status_code=403 if exc.code == "AccessDenied" else 400, detail=exc.message) from exc
    finally:
        lock.release()


@router.post("/{credential_id}/quota-requests/{request_id}/close-case")
def close_quota_case(
    credential_id: int, request_id: str, body: QuotaCaseCloseRequest,
    user: User = Depends(get_current_admin), db: Session = Depends(get_db),
) -> dict:
    if not body.confirm_close:
        raise HTTPException(status_code=400, detail="请确认关闭该申请对应的 AWS 支持工单")
    if not 1 <= len(request_id) <= 128 or not all(c.isascii() and (c.isalnum() or c == "-") for c in request_id):
        raise HTTPException(status_code=400, detail="申请编号格式无效")
    _, ak, sk = _owned_credential(db, user, credential_id)
    lock = instance_operation_lock(user.id, credential_id, body.region, "quota-case-" + request_id)
    if not lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="正在处理该工单，请稍后刷新状态")
    try:
        result = quota_requests.close_case(ak, sk, body.region, request_id)
        try:
            db.add(OperationLog(
                user_id=user.id, action="close_quota_case", region=body.region,
                target=request_id, status="success",
                message=f"{result['message']} (credential=#{credential_id})",
            ))
            db.commit()
        except Exception:
            db.rollback()
            result["message"] += " 操作日志暂未保存，工单关闭结果以 AWS 确认为准。"
        return result
    except ls.LightsailError as exc:
        db.add(OperationLog(
            user_id=user.id, action="close_quota_case", region=body.region,
            target=request_id, status="error", message=f"{exc.message} (credential=#{credential_id})",
        ))
        db.commit()
        raise HTTPException(status_code=403 if exc.code in {"AccessDenied", "SupportPlanRequired"} else 400, detail=exc.message) from exc
    finally:
        lock.release()


@router.get("/{credential_id}/credits")
def credit_balance(
    credential_id: int, response: Response,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
) -> dict:
    cred, _, _ = _owned_credential(db, user, credential_id)
    response.headers["Cache-Control"] = "no-store"
    return billing_snapshots.read(db, user.id, cred)


@router.get("/{credential_id}/quota-requests/{request_id}/communications")
def get_quota_communications(
    credential_id: int, request_id: str, response: Response,
    region: str = Query(pattern=r"^[a-z]{2}(?:-[a-z]+)+-\d+$", max_length=40),
    next_token: str | None = Query(default=None, max_length=16384),
    user: User = Depends(get_current_admin), db: Session = Depends(get_db),
) -> dict:
    _, ak, sk = _owned_credential(db, user, credential_id)
    response.headers["Cache-Control"] = "no-store"
    try:
        return quota_requests.communications(ak, sk, region, request_id, next_token)
    except ls.LightsailError as exc:
        raise HTTPException(status_code=403 if exc.code in {"AccessDenied", "SupportPlanRequired"} else 400, detail=exc.message) from exc


@router.post("/{credential_id}/quota-requests/{request_id}/communications")
def send_quota_communication(
    credential_id: int, request_id: str, body: QuotaCaseMessageRequest,
    user: User = Depends(get_current_admin), db: Session = Depends(get_db),
) -> dict:
    if not body.confirm_send:
        raise HTTPException(status_code=400, detail="请确认向当前凭证对应的 AWS 工单发送消息")
    _, ak, sk = _owned_credential(db, user, credential_id)
    lock = instance_operation_lock(user.id, credential_id, body.region, "quota-case-" + request_id)
    if not lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="该工单正在处理，请稍后刷新消息")
    try:
        result = quota_requests.send_communication(ak, sk, body.region, request_id, body.message)
        # Never log correspondence text, which can contain account details or secrets.
        try:
            db.add(OperationLog(user_id=user.id, action="reply_quota_case", region=body.region,
                                target=request_id, status="success", message=f"已发送工单消息 (credential=#{credential_id})"))
            db.commit()
        except Exception:
            db.rollback()
            result["message"] += " 操作日志暂未保存，发送结果以上述 AWS 确认为准。"
        return result
    except ls.LightsailError as exc:
        raise HTTPException(status_code=403 if exc.code in {"AccessDenied", "SupportPlanRequired"} else 400, detail=exc.message) from exc
    finally:
        lock.release()
