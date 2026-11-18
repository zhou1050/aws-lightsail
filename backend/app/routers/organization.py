import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_admin
from app.models import OperationLog, User
from app.schemas import OrganizationAccountCreate
from app.services import organization_accounts
from app.services import lightsail as ls
from app.services.operation_locks import instance_operation_lock
from app.services.traffic import NoCredentialsError, get_user_aws_keys_and_cred

router = APIRouter(prefix="/organization", tags=["organization"])


def _keys(user: User, credential_id: int):
    try:
        return get_user_aws_keys_and_cred(user, credential_id)
    except (NoCredentialsError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("")
async def organization_overview(
    credential_id: int = Query(...),
    user: User = Depends(get_current_admin),
) -> dict:
    ak, sk, _ = _keys(user, credential_id)
    try:
        return await asyncio.to_thread(organization_accounts.overview, ak, sk)
    except ls.LightsailError as exc:
        raise HTTPException(status_code=403 if exc.code == "AccessDenied" else 400, detail=exc.message) from exc


@router.post("/accounts")
async def create_organization_account(
    body: OrganizationAccountCreate,
    credential_id: int = Query(...),
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> dict:
    if not body.confirm_billing:
        raise HTTPException(status_code=400, detail="请先确认由组织管理账户统一结算新账户费用")
    ak, sk, cred = _keys(user, credential_id)
    lock = instance_operation_lock(user.id, cred.id, "aws-organization", "create-account")
    if not lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="正在提交子账户创建请求，请稍后刷新创建记录")
    try:
        result = await asyncio.to_thread(
            organization_accounts.create_account, ak, sk, body.account_name, body.email
        )
        result["account_name"] = result.get("account_name") or body.account_name
        db.add(OperationLog(
            user_id=user.id, action="create_organization_account",
            target=result["request_id"], status="error" if result["state"] == "FAILED" else "success",
            message=f"子账户创建请求 {result['state']} (credential=#{cred.id})",
        ))
        db.commit()
        return result
    except ls.LightsailError as exc:
        db.add(OperationLog(
            user_id=user.id, action="create_organization_account", status="error",
            message=f"{exc.message} (credential=#{cred.id})",
        ))
        db.commit()
        raise HTTPException(status_code=403 if exc.code == "AccessDenied" else 400, detail=exc.message) from exc
    finally:
        lock.release()
