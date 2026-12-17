from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from app.database import get_db
from app.deps import get_current_admin
from app.models import SavedBatchScript, User

router = APIRouter(prefix="/saved-scripts", tags=["saved-scripts"])

class ScriptBody(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    command: str = Field(min_length=1, max_length=8000)
    timeout_seconds: int = Field(default=60, ge=1, le=300)
    concurrency: int = Field(default=3, ge=1, le=10)

def output(row):
    return dict(id=row.id, name=row.name, command=row.command,
                timeout_seconds=row.timeout_seconds, concurrency=row.concurrency)

def owned(db, user, script_id):
    row = db.query(SavedBatchScript).filter_by(id=script_id, user_id=user.id).first()
    if row is None: raise HTTPException(status_code=404, detail="脚本不存在")
    return row

@router.get("")
def list_scripts(response: Response, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    return [output(row) for row in db.query(SavedBatchScript).filter_by(user_id=user.id).order_by(SavedBatchScript.id).all()]

def save(row, body, db):
    if not body.name.strip() or not body.command.strip():
        raise HTTPException(status_code=422, detail="名称和脚本不能为空")
    row.name = body.name.strip()
    row.command = body.command
    row.timeout_seconds = body.timeout_seconds
    row.concurrency = body.concurrency
    db.add(row)
    db.commit()
    return output(row)

@router.post("")
def create_script(body: ScriptBody, response: Response, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    return save(SavedBatchScript(user_id=user.id), body, db)

@router.put("/{script_id}")
def update_script(script_id: int, body: ScriptBody, response: Response, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    return save(owned(db, user, script_id), body, db)

@router.delete("/{script_id}")
def delete_script(script_id: int, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    db.delete(owned(db, user, script_id))
    db.commit()
    return {"message": "已删除"}
