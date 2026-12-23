import unittest
from datetime import timedelta
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.asset_models import Asset, Binding, Hop, Line, NodeRef, PanelRef, PathRevision
from app.database import Base
from app.komari_models import KomariBinding
from app.models import InstanceSetting, User, utcnow
from app.program_models import ProgramRevision
from app.routers import migration_drills as drills


class MigrationDrillTest(unittest.TestCase):
    def test_cross_provider_drill_rollback_and_scope(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        now = utcnow()
        with Session(engine) as db, patch.object(drills.komari, "site", return_value="https://fixture"):
            user = User(id=1)
            for i, source in ((1, "aws"), (2, "external")):
                db.add(Asset(id=i, setting_id=i, setting_created_at=now, user_id=1, name=str(i),
                             region="fixture", source=source, lifecycle="idle" if i == 2 else "in_use"))
                db.add(InstanceSetting(id=i, user_id=1, instance_name=str(i), region="fixture", created_at=now,
                                       xiaov2board_node_id=7 if i == 1 else None,
                                       xiaov2board_node_type="v2node" if i == 1 else None))
                db.add(ProgramRevision(user_id=1, setting_id=i, setting_created_at=now,
                                       metadata_json={"system": "Linux", "architecture": "x86_64"}))
            db.add(PanelRef(id=1, key="xiaov2board:legacy"))
            db.add(NodeRef(id=1, panel_id=1, node_type="v2node", remote_id=8))
            db.add(Binding(asset_id=1, node_id=1))
            db.add(Line(id=1, user_id=1, name="fixture"))
            for i in (1, 2):
                db.add(PathRevision(id=i, line_id=1, path_key=str(i), revision=1))
                db.add(Hop(asset_id=1, path_revision_id=i, position=1, role="relay"))
            db.add(KomariBinding(asset_id=2, site="https://fixture", node_uuid="fixture", metrics={
                "sample_at": now.isoformat(), "ram_total": 1024**3, "ram_used": 0,
                "disk_total": 1024**3, "disk_used": 0,
            }))
            db.commit()
            body = drills.Plan(request_key="fixture-01", source_id=1, target_id=2, ram_mib=128, disk_mib=512,
                               backup_ref="fixture-backup", opens_at=now, closes_at=now + timedelta(hours=1),
                               scenario="cutover_fails")
            result = drills.create(body, user, db)
            self.assertEqual(result["result"]["outcome"], "simulated_rollback")
            self.assertEqual(result["result"]["source_nodes"], [["v2node", 7], ["v2node", 8]])
            self.assertEqual(len(result["result"]["affected_paths"]), 2)
            self.assertEqual(drills.create(body, user, db)["id"], result["id"])
            db.rollback()
            blocked = drills.create(body.model_copy(update={"request_key": "fixture-02", "disk_mib": 2048}), user, db)
            self.assertEqual(blocked["result"]["outcome"], "blocked")
            with self.assertRaises(HTTPException):
                drills.archive(result["id"], User(id=2), db)
            db.rollback()
            self.assertIsNotNone(drills.archive(result["id"], user, db)["archived_at"])
            self.assertEqual(db.get(InstanceSetting, 1).xiaov2board_node_id, 7)
            self.assertEqual(db.get(Asset, 2).lifecycle, "idle")

            self.assertEqual([r["id"] for r in drills.history(user, db, blocked["id"])], [result["id"]])
            self.assertEqual(drills.history(User(id=2), db), [])
            with self.assertRaises(HTTPException):
                drills.history(user, db, 2**64)
            db.rollback()
            for delta in (-21, 10):
                db.query(ProgramRevision).update({"observed_at": now + timedelta(minutes=delta)})
                db.commit()
                stale = drills.create(body.model_copy(update={"request_key": f"clock-{delta}"}), user, db)
                self.assertEqual(stale["result"]["outcome"], "needs_review")
