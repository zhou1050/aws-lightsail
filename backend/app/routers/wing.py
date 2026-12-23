"""Owner-only gateway to the private Ctyun executor."""
import asyncio
from collections import Counter
from hashlib import sha256
import logging
import os
import re

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import ValidationError

from app.ctyun_import import Record, reconcile
from app.database import SessionLocal
from app.deps import get_current_admin
from app.models import User
from app.services.task_queue import write_lock

router = APIRouter(prefix="/wing", tags=["ctyun"])
ROOT = "http://ctyun-api:3000/api/"
OWNER = 1
TOKEN = os.getenv("NK_BRIDGE", "")
logger = logging.getLogger(__name__)


def allowed(path, method):
    if not re.fullmatch(r"[A-Za-z0-9_/-]+", path) or "//" in path:
        return False
    if path.startswith(("cloud/", "ip-tools/")):
        return True
    if path == "nk/proxy-config":
        return method == "GET"
    if path == "nk/proxy":
        return method in ("GET", "POST")
    return (path == "auth/agree" and method == "POST") or (
        method == "GET" and (path in ("events", "auth/me", "tasks") or path.startswith("tasks/"))
    )


@router.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def proxy(path: str, request: Request, user: User = Depends(get_current_admin)):
    if not TOKEN or user.id != OWNER or not allowed(path, request.method):
        raise HTTPException(403, "无天翼云访问权限")
    if request.method != "GET" and request.headers.get("x-app") != "1":
        raise HTTPException(403, "缺少操作标识")
    body = await request.body()
    if len(body) > 2_097_152:
        raise HTTPException(413, "请求过大")
    client = httpx.AsyncClient(trust_env=False, timeout=httpx.Timeout(120, connect=5))
    headers = {"X-NK-Bridge": TOKEN, "X-App": "1"}
    if body:
        headers["Content-Type"] = "application/json"
    try:
        req = client.build_request(request.method, ROOT + path, params=request.query_params,
                                   headers=headers, content=body)
        result = await client.send(req, stream=True)
        output = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
        if path == "events" and result.status_code == 200:
            async def events():
                try:
                    async with asyncio.timeout(300):
                        async for chunk in result.aiter_bytes():
                            yield chunk
                except (TimeoutError, httpx.HTTPError):
                    return
                finally:
                    await client.aclose()
            return StreamingResponse(events(), media_type="text/event-stream", headers=output)
        payload = await result.aread()
        await client.aclose()
        return Response(payload, result.status_code, headers=output, media_type="application/json")
    except httpx.HTTPError:
        await client.aclose()
        raise HTTPException(502, "天翼云执行器连接失败，请先核对任务，避免重复提交") from None


def records(servers):
    names = Counter((s.get("region"), s.get("name")) for s in servers)
    for s in servers:
        if s.get("provider") != "ctyun" or not s.get("accountId"):
            continue
        try:
            row = Record(account=str(s["accountId"]), region=s.get("region"), instance_id=s.get("instanceId"),
                         name=s.get("name"), ip=s.get("publicIp"), status=s.get("status"),
                         flavor=f"{s['cpu']}C / {s['memory']} GB" if s.get("cpu") and s.get("memory") else None)
        except ValidationError:
            continue
        if row.ip.is_global and not row.ip.is_multicast:
            if names[row.region, row.name] > 1:
                suffix = sha256(f"{row.account}/{row.instance_id}".encode()).hexdigest()[:8]
                row.name = f"{row.name[:115]} · {suffix}"
            yield row


def sync():
    try:
        with httpx.Client(trust_env=False, timeout=10) as client:
            state = client.get(ROOT + "cloud/state", headers={"X-NK-Bridge": TOKEN}).raise_for_status().json()
        items = list(records(state["servers"]))
        for start in range(0, len(items), 50):
            with SessionLocal() as db, db.begin():
                write_lock(db)
                reconcile(db, OWNER, items[start:start+50], apply=True)
    except Exception as error:
        logger.warning("天翼云资产同步失败，将在下轮重试 (%s)", type(error).__name__)
