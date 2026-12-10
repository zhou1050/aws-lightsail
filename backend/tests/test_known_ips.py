import unittest
from datetime import datetime, timedelta, timezone
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app.database import Base
from app.models import User, AwsCredential, InstanceKnownIp, InstanceLoginCheck
from app.services import known_ips
from app.services.login_checks import instance_stamp


class KnownIpTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)
        self.db.add(User(id=1, username="admin", password_hash="unused"))
        self.db.flush()
        self.db.add_all([AwsCredential(id=i, user_id=1, access_key_id_enc="x", secret_access_key_enc="x") for i in [1, 2]])
        self.db.commit()
        self.raw = dict(name="SG18", region="ap-southeast-1", public_ip="192.0.2.18", state="running", created_at=datetime(2026, 12, 1, tzinfo=timezone.utc), blueprint_id="debian_12")

    def test_stop_keeps_display_history_without_changing_live_ip(self):
        known_ips.remember(self.db, 1, 2, self.raw)
        self.db.commit()
        stopped = {**self.raw, "public_ip": None, "state": "stopped"}
        known_ips.remember(self.db, 1, 2, stopped)
        self.assertEqual(known_ips.fields(self.db, 1, 2, stopped)["last_known_public_ip"], "192.0.2.18")
        self.assertIsNone(stopped["public_ip"])
        self.assertEqual(known_ips.fields(self.db, 1, 2, stopped)["last_known_ip_seen_at"].utcoffset(), timedelta(0))
        self.db.close()
        with Session(self.engine) as db:
            self.assertEqual(known_ips.fields(db, 1, 2, stopped)["last_known_public_ip"], "192.0.2.18")

    def test_new_ip_replaces_previous_but_older_cache_cannot_overwrite_it(self):
        now = datetime.now(timezone.utc)
        old = {**self.raw, "_ip_observed_at": now - timedelta(minutes=5)}
        new = {**self.raw, "public_ip": "192.0.2.19", "_ip_observed_at": now}
        for raw in [old, new, old]: known_ips.remember(self.db, 1, 2, raw)
        self.assertEqual(known_ips.fields(self.db, 1, 2, new)["last_known_public_ip"], "192.0.2.19")

    def test_accounts_regions_and_recreated_instances_are_isolated(self):
        known_ips.remember(self.db, 1, 2, self.raw)
        self.assertEqual(known_ips.fields(self.db, 1, 1, self.raw), {})
        self.assertEqual(known_ips.fields(self.db, 1, 2, {**self.raw, "region": "ap-east-1"}), {})
        self.assertEqual(known_ips.fields(self.db, 1, 2, {**self.raw, "created_at": datetime(2026, 12, 2, tzinfo=timezone.utc)}), {})

    def test_preexisting_login_observation_recovers_only_matching_instance(self):
        self.db.add(InstanceLoginCheck(user_id=1, credential_id=2, region=self.raw["region"], instance_name=self.raw["name"], status="healthy", message="ok", checked_ip="192.0.2.18", password_stamp="x", instance_stamp=instance_stamp(self.raw)))
        self.db.flush()
        stopped = {**self.raw, "public_ip": None}
        self.assertEqual(known_ips.fields(self.db, 1, 2, stopped)["last_known_public_ip"], "192.0.2.18")
        self.assertEqual(known_ips.fields(self.db, 1, 2, {**stopped, "blueprint_id": "different"}), {})

    def test_missing_invalid_and_unknown_instance_addresses_are_not_recorded(self):
        for changes in [{"public_ip": None}, {"public_ip": "invalid"}, {"created_at": None}]:
            known_ips.remember(self.db, 1, 2, {**self.raw, **changes})
        self.assertEqual(self.db.query(InstanceKnownIp).count(), 0)
        self.assertEqual(known_ips.fields(self.db, 1, 2, {**self.raw, "public_ip": None}), {})


class KnownIpReadContentionTests(unittest.IsolatedAsyncioTestCase):
    async def test_cached_list_returns_while_another_connection_holds_write_lock(self):
        import asyncio
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from app.routers import instances
        from app.services import instance_cache
        with tempfile.TemporaryDirectory() as folder:
            engine = create_engine("sqlite:///" + str(Path(folder) / "test.db"), connect_args={"timeout": 0.05, "check_same_thread": False})
            with engine.connect() as connection:
                connection.exec_driver_sql("PRAGMA journal_mode=WAL")
            Base.metadata.create_all(engine)
            with Session(engine) as seed:
                seed.add(User(id=9501, username="reader", password_hash="unused"))
                seed.flush()
                seed.add(AwsCredential(id=9502, user_id=9501, access_key_id_enc="unused", secret_access_key_enc="unused"))
                seed.commit()
            raw = dict(name="server", region="ap-southeast-1", public_ip="192.0.2.1", state="running", created_at=datetime.now(timezone.utc), blueprint_id="debian_12")
            key = (9501, 9502)
            instance_cache.store_snapshot(key, {raw["region"]: [raw]})
            try:
                with Session(engine) as db, engine.connect() as writer:
                    user = db.get(User, 9501)
                    list(user.credentials)
                    writer.exec_driver_sql("BEGIN IMMEDIATE")
                    with patch.object(known_ips, "persist_observations"):
                        rows = await instances.list_instances(credential_id=9502, refresh=False, user=user, db=db)
                        await asyncio.sleep(0.01)
                    self.assertEqual(rows[0].public_ip, "192.0.2.1")
                    writer.rollback()
            finally:
                instance_cache.drop(key)
                engine.dispose()

    def test_background_write_failure_does_not_escape_into_page_reads(self):
        from unittest.mock import MagicMock, patch
        from sqlalchemy.exc import OperationalError
        db = MagicMock()
        db.__enter__.return_value.execute.side_effect = OperationalError("sql", {}, Exception("locked"))
        raw = dict(name="server", region="ap-southeast-1", public_ip="192.0.2.1", created_at=datetime.now(timezone.utc))
        with patch.object(known_ips, "SessionLocal", return_value=db):
            known_ips.persist_observations(1, 2, [raw])
        db.__enter__.return_value.commit.assert_not_called()


class AddressSaveDeduplicationTests(unittest.IsolatedAsyncioTestCase):
    async def test_same_account_background_saves_do_not_queue_duplicate_writers(self):
        import asyncio
        from unittest.mock import patch
        from app.routers import instances
        started, release = asyncio.Event(), asyncio.Event()
        async def worker(*args):
            started.set()
            await release.wait()
        with patch.object(instances.asyncio, "to_thread", side_effect=worker) as run:
            first = asyncio.create_task(instances._remember_addresses(7501, 7502, []))
            await started.wait()
            self.assertEqual(await instances._remember_addresses(7501, 7502, []), (None, []))
            release.set()
            await first
            self.assertEqual(run.call_count, 1)
            self.assertNotIn((7501, 7502), instances._address_saves)
