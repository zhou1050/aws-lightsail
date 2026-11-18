import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query

from app.deps import get_current_user
from app.models import User
from app.services import resource_inventory
from app.services import lightsail as ls
from app.services.traffic import NoCredentialsError, get_user_aws_keys_and_cred

router = APIRouter(prefix="/resources", tags=["resources"])


def _keys(user: User, credential_id: int):
    try:
        ak, sk, _ = get_user_aws_keys_and_cred(user, credential_id)
        return ak, sk
    except (NoCredentialsError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/regions")
async def regions(
    credential_id: int = Query(...),
    user: User = Depends(get_current_user),
) -> list[str]:
    ak, sk = _keys(user, credential_id)
    try:
        return await asyncio.to_thread(resource_inventory.enabled_regions, ak, sk)
    except ls.LightsailError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc


@router.get("")
async def inventory(
    credential_id: int = Query(...),
    region: str | None = Query(None),
    user: User = Depends(get_current_user),
) -> dict:
    ak, sk = _keys(user, credential_id)
    try:
        return await asyncio.to_thread(resource_inventory.scan, ak, sk, region)
    except ls.LightsailError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc
