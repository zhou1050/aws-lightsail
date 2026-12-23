"""Import a normalized read-only Ctyun inventory export."""
import argparse
import json
from pathlib import Path

from pydantic import BaseModel, Field, IPvAnyAddress, TypeAdapter
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from app.asset_models import Asset, AssetDetails, CtyunAssetRef
from app.database import engine, init_db
from app.models import InstanceSetting, User
from app.services.task_queue import write_lock


class Record(BaseModel):
    account: str = Field(min_length=1, max_length=64)
    region: str = Field(min_length=1, max_length=32)
    instance_id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=128)
    ip: IPvAnyAddress
    status: str | None = Field(default=None, max_length=64)
    flavor: str | None = Field(default=None, max_length=128)


def reconcile(db, user_id, records, apply=False):
    user = db.get(User, user_id)
    if not user or not user.is_admin:
        raise ValueError("需要有效的管理员 ID")
    keys = [(r.account, r.region, r.instance_id) for r in records]
    if len(set(keys)) != len(keys):
        raise ValueError("清单包含重复云主机标识")
    has_mapping = inspect(db.connection()).has_table(CtyunAssetRef.__tablename__)
    result = []
    for record, key in zip(records, keys):
        ref = db.get(CtyunAssetRef, (user_id, *key)) if has_mapping else None
        asset = db.get(Asset, ref.asset_id) if ref else None
        action = "create"
        if ref:
            action = "review"
            setting = db.get(InstanceSetting, asset.setting_id) if asset else None
            if (asset and setting and asset.user_id == setting.user_id == user_id
                    and setting.credential_id is None and asset.source == "external"
                    and asset.setting_created_at == setting.created_at):
                action = "unchanged" if setting.external_host == str(record.ip) else "review_ip_change"
                if apply:
                    ref.cloud_status, ref.flavor = record.status, record.flavor
        else:
            conflict = db.scalar(select(InstanceSetting.id).where(
                InstanceSetting.user_id == user_id, InstanceSetting.credential_id.is_(None),
                (InstanceSetting.external_host == str(record.ip)) |
                ((InstanceSetting.instance_name == record.name) & (InstanceSetting.region == record.region))
            ).limit(1))
            if conflict is not None:
                action = "review_existing_external"
            elif apply:
                setting = InstanceSetting(user_id=user_id, region=record.region, instance_name=record.name,
                                          external_host=str(record.ip), monitor_enabled=False, auto_change_ip=False)
                db.add(setting)
                db.flush()
                asset = Asset(user_id=user_id, setting_id=setting.id, setting_created_at=setting.created_at,
                              source="external", name=setting.instance_name, region=setting.region)
                db.add(asset)
                db.flush()
                db.add(AssetDetails(asset_id=asset.id, provider="ctyun", country="", currency="CNY", tags=[]))
                db.add(CtyunAssetRef(user_id=user_id, account=record.account, region=record.region,
                                     instance_id=record.instance_id, asset_id=asset.id,
                                     cloud_status=record.status, flavor=record.flavor))
                db.flush()
        result.append({"instance_id": record.instance_id, "action": action})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--owner", type=int, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    records = TypeAdapter(list[Record]).validate_json(args.file.read_bytes())
    if args.apply:
        init_db()
    with Session(engine) as db, db.begin():
        if args.apply:
            write_lock(db)
        result = reconcile(db, args.owner, records, args.apply)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
