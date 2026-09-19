from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_admin
from app.models import User
from app.schemas import StartupTemplateOut, StartupTemplateUpdate
from app.services import lightsail as ls
from app.services import startup_script as startup_scripts

router = APIRouter(prefix="/startup-script", tags=["startup-script"])

_ONE_LINER = "wget -qO /root/setup.sh {{SCRIPT_URL}} && bash /root/setup.sh 模式={{MODE|1}}"
_ONE_LINER_PINNED = (
    'wget -qO /root/setup.sh {{SCRIPT_URL}} && echo "{{SCRIPT_SHA256}}  /root/setup.sh" '
    "| sha256sum -c - && bash /root/setup.sh 模式={{MODE|1}}"
)


def _examples() -> list[dict[str, str]]:
    return [
        {
            "name": "完整流程：装 v2node、按面板节点配置自动判断档位、运行 r7",
            "note": "适用于当前的 r7（它不接受参数，且要求 v2node 已装好）。R7_URL、R7_SHA256 在变量里设置，升级 r7 只改这两个值。",
            "text": startup_scripts.recommended_template(),
        },
        {
            "name": "一行命令：下载脚本并带参数运行",
            "note": "适用于自己会安装 v2node、并支持命令行参数的新版脚本。SCRIPT_URL 在变量里设置；MODE 默认 1，某台实例要改就在该实例的变量里设置 MODE。",
            "text": _ONE_LINER,
        },
        {
            "name": "一行命令：带 sha256 校验",
            "note": "同上，多一步哈希校验，脚本被替换或下载不全时会拒绝运行。",
            "text": _ONE_LINER_PINNED,
        },
    ]


def _out(db: Session) -> StartupTemplateOut:
    default = startup_scripts.load_default(db)
    return StartupTemplateOut(
        script=default.script,
        mode=default.mode,
        variables=default.variables,
        builtin_variables=startup_scripts.BUILTIN_VARIABLES,
        recommended_template=startup_scripts.recommended_template(),
        examples=_examples(),
        updated_at=default.updated_at,
    )


@router.get("/default", response_model=StartupTemplateOut)
def get_default_template(
    _: User = Depends(get_current_admin), db: Session = Depends(get_db)
) -> StartupTemplateOut:
    return _out(db)


@router.put("/default", response_model=StartupTemplateOut)
def save_default_template(
    body: StartupTemplateUpdate,
    _: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> StartupTemplateOut:
    try:
        variables = startup_scripts.check_variables(body.variables)
        text = (body.script or "").strip()
        if text:
            startup_scripts.validate(text, body.mode, variables=variables)
    except ls.LightsailError as exc:
        raise HTTPException(status_code=422, detail=exc.message) from exc
    startup_scripts.save_default(db, script=text, mode=body.mode, variables=variables)
    db.commit()
    return _out(db)
