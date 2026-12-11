"""Command audit summaries in an independent, short transaction."""
import logging
from sqlalchemy.exc import SQLAlchemyError
from app.database import SessionLocal
from app.models import OperationLog


def record(user_id: int, action: str, region: str, name: str, status: str, summary: str) -> bool:
    try:
        with SessionLocal() as db:
            db.add(OperationLog(user_id=user_id, action=action, region=region, target=name, status=status, message=summary))
            db.commit()
        return True
    except SQLAlchemyError:
        logging.getLogger(__name__).warning("命令结果已产生，但操作日志暂未保存（数据库繁忙）")
        return False
