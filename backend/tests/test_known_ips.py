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
