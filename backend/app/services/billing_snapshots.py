import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal

from app.models import AccountBillingSnapshot


def stamp(cred):
    return hashlib.sha256((cred.access_key_id_enc + cred.secret_access_key_enc).encode()).hexdigest()


def _encode(value):
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(type(value).__name__)


def read(db, user_id, cred):
    row = db.query(AccountBillingSnapshot).filter_by(user_id=user_id, credential_id=cred.id).first()
    if row is None or row.credential_stamp != stamp(cred):
        return {"cached": False, "costs": None, "balances": None, "free_tier": None}
    return {**json.loads(row.payload), "cached": True, "snapshot_at": row.updated_at.replace(tzinfo=timezone.utc).isoformat()}


def recent(result, seconds=600):
    if not result.get("cached") or not result.get("cost_query_performed"):
        return False
    return (datetime.now(timezone.utc) - datetime.fromisoformat(result["snapshot_at"])).total_seconds() < seconds


def save(db, user_id, cred, result):
    row = db.query(AccountBillingSnapshot).filter_by(user_id=user_id, credential_id=cred.id).first()
    if row is None:
        row = AccountBillingSnapshot(user_id=user_id, credential_id=cred.id)
        db.add(row)
    row.credential_stamp = stamp(cred)
    row.payload = json.dumps(result, default=_encode, ensure_ascii=False)
    row.updated_at = datetime.now(timezone.utc)
