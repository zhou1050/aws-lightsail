import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.asset_models import CtyunAssetRef
from app.ctyun_import import Record, reconcile
from app.database import Base
from app.routers.assets import CtyunImportInput, import_ctyun
from app.models import InstanceSetting, User


class CtyunImportTest(unittest.TestCase):
    def test_preview_apply_repeat_and_ip_guard(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        record = Record(account="demo", region="demo", instance_id="ecs-1", name="demo", ip="192.0.2.1")
        with Session(engine) as db:
            db.add(User(id=1, username="demo", password_hash="unused", is_admin=True))
            db.commit()
            self.assertEqual(reconcile(db, 1, [record])[0]["action"], "create")
            self.assertEqual(db.query(InstanceSetting).count(), 0)
            result = import_ctyun(CtyunImportInput(records=[record], apply=True), db.get(User, 1), db)
            self.assertEqual(result[0]["action"], "create")
            self.assertEqual(reconcile(db, 1, [record], apply=True)[0]["action"], "unchanged")
            changed = Record.model_validate(dict(record.model_dump(), ip="192.0.2.2"))
            self.assertEqual(reconcile(db, 1, [changed], apply=True)[0]["action"], "review_ip_change")
            self.assertEqual(db.query(InstanceSetting).one().external_host, "192.0.2.1")
            self.assertEqual(db.query(CtyunAssetRef).count(), 1)
