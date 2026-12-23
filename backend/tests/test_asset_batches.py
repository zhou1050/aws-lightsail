import unittest

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.asset_models import Asset, AssetDetails, Hop, Line, PathRevision
from app.database import Base
from app.models import User, utcnow
from app.routers.asset_batches import PreviewInput, execute, preview
from app.routers.assets import DetailsInput, update_details


class AssetBatchesTest(unittest.TestCase):
    def test_partial_apply_idempotency_and_revision_guarded_restore(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            who = User(id=1)
            db.add_all(Asset(id=i, user_id=1, setting_id=i, setting_created_at=utcnow(),
                             source="external", region="fixture", name=str(i)) for i in (1, 2))
            db.commit()
            update_details(1, DetailsInput(provider="retain", tags=["old"]), who, db)
            draft = preview(PreviewInput(asset_ids=[1, 2, 2], tags=["new"], group_name="test"), who, db)
            update_details(2, DetailsInput(tags=["concurrent"]), who, db)
            with self.assertRaises(HTTPException):
                execute(draft["id"], "apply", User(id=2), db)
            db.rollback()
            first = execute(draft["id"], "apply", who, db)
            self.assertEqual([r["status"] for r in first["rows"]], ["applied", "conflict"])
            self.assertEqual(db.get(AssetDetails, 1).provider, "retain")
            self.assertEqual(db.get(AssetDetails, 2).tags, ["concurrent"])
            self.assertEqual(execute(draft["id"], "apply", who, db), first)
            db.rollback()
            reverted = execute(draft["id"], "undo", who, db)
            self.assertEqual(reverted["rows"][0]["undo_status"], "restored")
            self.assertEqual(db.get(AssetDetails, 1).tags, ["old"])
            self.assertEqual(db.get(AssetDetails, 1).provider, "retain")
            self.assertEqual(execute(draft["id"], "undo", who, db), reverted)
            db.rollback()
            second = preview(PreviewInput(asset_ids=[1], tags=["another"]), who, db)
            execute(second["id"], "apply", who, db)
            update_details(1, DetailsInput(provider="changed", tags=["another"]), who, db)
            self.assertEqual(execute(second["id"], "undo", who, db)["rows"][0]["undo_status"], "conflict")
            self.assertEqual(db.get(AssetDetails, 1).tags, ["another"])

    def test_path_role_guard_is_rechecked_at_apply(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            who = User(id=1)
            db.add(Asset(id=1, user_id=1, setting_id=1, setting_created_at=utcnow(),
                         source="external", region="fixture", name="fixture"))
            db.commit()
            update_details(1, DetailsInput(roles=["entry"]), who, db)
            draft = preview(PreviewInput(asset_ids=[1], roles=[]), who, db)
            db.add_all([Line(id=1, user_id=1, name="fixture"),
                        PathRevision(id=1, line_id=1, path_key="fixture", revision=1, started_at=utcnow()),
                        Hop(path_revision_id=1, position=0, asset_id=1, role="entry")])
            db.commit()
            self.assertEqual(execute(draft["id"], "apply", who, db)["rows"][0]["status"], "role_in_use")
