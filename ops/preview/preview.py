"""8081 only. Never start the production scheduler or worker."""
import json
from contextlib import asynccontextmanager

from app.main import app
from app.database import init_db, SessionLocal
from app.seed import seed_admin
from app.models import InstanceSetting, ServerOpsProfile, User, utcnow
from app.asset_models import Asset, AssetRole, Line, Hop, PathRevision


@asynccontextmanager
async def preview_lifespan(_):
    init_db()
    with SessionLocal() as db:
        seed_admin(db)
        owner = db.query(User).filter_by(username="preview").one()
        if not db.query(Asset).count() and not db.query(InstanceSetting).count() and not db.query(Line).count():
            line = Line(user_id=owner.id, name="示例 · 双中转")
            db.add(line)
            db.flush()
            path = PathRevision(line_id=line.id, path_key="demo", revision=1)
            db.add(path)
            db.flush()
            for i, role in enumerate(("entry", "relay", "relay", "exit", None)):
                now = utcnow()
                name = f"DEMO-{i+1:02}"
                setting = InstanceSetting(user_id=owner.id, instance_name=name, region="external", created_at=now)
                db.add(setting)
                db.flush()
                asset = Asset(user_id=owner.id, name=name, region="external", source="external",
                              setting_id=setting.id, setting_created_at=now, lifecycle="in_use" if role else "idle")
                db.add(asset)
                db.flush()
                if role:
                    db.add(AssetRole(asset_id=asset.id, role=role))
                    db.add(Hop(path_revision_id=path.id, position=i, asset_id=asset.id, role=role))
            db.commit()
        for i, setting in enumerate(db.query(InstanceSetting).filter_by(user_id=owner.id).order_by(InstanceSetting.id).limit(4)):
            if setting.instance_name != f"DEMO-{i+1:02}" or db.query(ServerOpsProfile).filter_by(setting_id=setting.id).first():
                continue
            setting.external_host = f"192.0.2.{i+1}"
            report = {"ssh": "ok", "service_scan": "ok", "units": [
                {"unit": "demo.service", "state": "failed" if i == 0 else "active",
                 "log_matches": int(i == 1), "log_categories": {"auth": int(i == 1)}}]}
            db.add(ServerOpsProfile(setting_id=setting.id, enrolled_host=setting.external_host,
                                    ssh_port=22, ssh_user="demo", fingerprint="demo", aws_auth="saved",
                                    summary_json=json.dumps(report), checked_at=utcnow()))
        db.commit()
    yield


app.router.lifespan_context = preview_lifespan
