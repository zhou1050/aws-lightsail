import unittest
from unittest.mock import patch

from sqlalchemy import create_engine, event, inspect, select
from sqlalchemy.orm import Session

from app.asset_models import Asset, AssetRole, Binding, Hop, Line
from app import database
from app.database import Base
from app.models import AwsCredential, InstanceSetting, ServerOpsProfile, User, utcnow
from app.services.asset_inventory import backfill, read_assets, record_path


class AssetInventoryTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")

        @event.listens_for(self.engine, "connect")
        def enable_foreign_keys(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")

        Base.metadata.create_all(self.engine)
        self.addCleanup(self.engine.dispose)

    def test_resumable_import_and_legacy_conflicts(self):
        with Session(self.engine) as db, db.begin():
            db.add(User(id=1, username="owner", password_hash="test"))
            db.flush()
            db.add_all(InstanceSetting(id=i, user_id=1, region="external", instance_name="same",
                                       xiaov2board_node_type=kind, xiaov2board_node_id=9)
                       for i, kind in enumerate(("v2node", "trojan", None), 1))
        self.assertIn((3, "invalid_node_reference"), backfill(self.engine, batch_size=1))
        backfill(self.engine, batch_size=1)
        with Session(self.engine) as db:
            self.assertEqual(len(read_assets(db, 1)), 3)
            self.assertEqual(read_assets(db, 2), [])
            self.assertEqual(len(db.scalars(select(Binding)).all()), 2)
            self.assertEqual(db.get(InstanceSetting, 1).xiaov2board_node_id, 9)

    def test_multi_hop_paths_and_history(self):
        with Session(self.engine) as db, db.begin():
            db.add(Line(id=1, user_id=1, name="test"))
            db.add_all(Asset(id=i, user_id=1 if i != 5 else 2, setting_id=i, setting_created_at=utcnow(),
                             source="external", name=str(i), region="external") for i in range(1, 6))
            db.flush()
            db.add_all(AssetRole(asset_id=1, role=role) for role in ("entry", "relay"))
            self.assertEqual(record_path(db, 1, 1, "a", [1, 2, 3, 4]).revision, 1)
            self.assertEqual(record_path(db, 1, 1, "a", [1, 3, 2, 4]).revision, 2)
            self.assertEqual(record_path(db, 1, 1, "b", [1, 4]).revision, 1)
            with self.assertRaises(ValueError):
                record_path(db, 1, 1, "a", [1, 2, 1])
            with self.assertRaises(ValueError):
                record_path(db, 1, 1, "a", [1, 5])
            self.assertEqual(len(db.scalars(select(Hop)).all()), 10)

    def test_old_nonnullable_table_can_upgrade(self):
        with self.engine.begin() as conn:
            ddl = conn.exec_driver_sql(
                "SELECT sql FROM sqlite_master WHERE name = 'instance_settings'"
            ).scalar_one()
            conn.exec_driver_sql("DROP TABLE instance_settings")
            conn.exec_driver_sql(ddl.replace("credential_id INTEGER,", "credential_id INTEGER NOT NULL,"))

        self.assertFalse(next(c for c in inspect(self.engine).get_columns("instance_settings")
                              if c["name"] == "credential_id")["nullable"])
        with Session(self.engine) as db, db.begin():
            db.add(User(id=1, username="owner", password_hash="test"))
            db.flush()
            db.add(AwsCredential(id=1, user_id=1, access_key_id_enc="fixture", secret_access_key_enc="fixture"))
            db.flush()
            db.add(InstanceSetting(id=1, user_id=1, credential_id=1, region="test", instance_name="aws"))
            db.flush()
            db.add(ServerOpsProfile(setting_id=1, enrolled_host="example.test", ssh_port=22,
                                    ssh_user="test", password_enc="fixture", fingerprint="fixture", aws_auth="saved"))
        with patch.object(database, "engine", self.engine):
            database.init_db()
        with self.engine.connect() as conn:
            self.assertEqual(conn.exec_driver_sql("PRAGMA foreign_key_check").all(), [])
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(select(ServerOpsProfile.password_enc)), "fixture")
            self.assertEqual(db.get(InstanceSetting, 1).instance_name, "aws")

    def test_interrupted_batch_can_resume(self):
        with Session(self.engine) as db, db.begin():
            db.add(User(id=1, username="owner", password_hash="test"))
            db.flush()
            db.add_all(InstanceSetting(id=i, user_id=1, region="test", instance_name=str(i))
                       for i in range(1, 4))

        def interrupt(_, __, target):
            if target.setting_id == 2:
                raise RuntimeError("simulated interruption")

        event.listen(Asset, "before_insert", interrupt)
        try:
            with self.assertRaisesRegex(RuntimeError, "simulated interruption"):
                backfill(self.engine, batch_size=1)
        finally:
            event.remove(Asset, "before_insert", interrupt)
        with Session(self.engine) as db:
            self.assertEqual([row["asset_id"] for row in read_assets(db, 1)], [1])
        backfill(self.engine, batch_size=1)
        with Session(self.engine) as db:
            self.assertEqual(len(read_assets(db, 1)), 3)
