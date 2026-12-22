import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.asset_models import Asset, Hop, Line, PathRevision
from app.database import Base, get_db
from app.deps import get_current_admin
from app.komari_models import KomariBinding
from app.models import InstanceSetting, User, utcnow
from app.routers.komari import refresh_asset, router
from app.services import komari

NODE = "32d561a5-d3f1-4f7e-abe1-ebe44f04a589"
SITE = "https://komari.example"


class KomariSamplesTest(unittest.TestCase):
    def test_ping_window_order_and_coverage(self):
        end = datetime(2026, 12, 22, 0, 15, tzinfo=timezone.utc)
        start = end - timedelta(hours=1)
        def row(i, value, node=NODE, task=7):
            return {"time": (start + timedelta(minutes=5*i)).isoformat(), "client": node,
                    "task_id": task, "value": value}

        values = [10, 20, 40, -1, None, 50, 50, 50, None, 50, 50, 50]
        raw = [row(i, v) for i, v in enumerate(values) if v is not None]
        raw += [row(1, 20), row(4, 90, "other"), row(8, 99, task=8), row(12, 1)]
        points = komari.ping_points(list(reversed(raw)), NODE, 7, start, end)
        result = komari.summarize(points, end, start, 300)
        self.assertEqual(len(result["trend"]), 288)
        self.assertEqual((result["covered_buckets"], result["expected_buckets"]), (10, 12))
        self.assertEqual(result["observed_availability"], .9)
        self.assertIsNone(result["packet_loss"])
        self.assertIsNone(result["last_recovery"])
        self.assertEqual(komari.summarize(points[:3], end, start, 300)["sample_jitter"], 15)
        self.assertEqual(komari.summarize(points[:3], end, start, 300)["sample_p95"], 40)

    def test_report_order_identity_and_units(self):
        now = utcnow()
        report = komari.normalize_report([
            {"updated_at": (now - timedelta(seconds=10)).isoformat(), "uuid": NODE,
             "cpu": {"usage": 0}, "network": {"totalUp": 200, "totalDown": 100, "secret": "hidden"}},
            {"updated_at": now.isoformat(), "uuid": "wrong"},
            {"updated_at": (now - timedelta(minutes=10)).isoformat(), "cpu": {"usage": 20}},
            {"updated_at": "invalid"},
        ], NODE, now)
        self.assertEqual(report["cpu_pct"], 0)
        self.assertEqual(report["upload_total"], 200)
        self.assertNotIn("secret", str(report))


class KomariApiTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.now = utcnow() - timedelta(days=1)
        with Session(self.engine) as db, db.begin():
            for i in range(1, 5):
                db.add(InstanceSetting(id=i, user_id=1 if i < 4 else 2, region="test", instance_name=str(i),
                                       created_at=self.now, external_host=f"192.0.2.{i}"))
                db.add(Asset(id=i, user_id=1 if i < 4 else 2, setting_id=i, setting_created_at=self.now,
                             source="external", name=str(i), region="test"))
            db.add(KomariBinding(asset_id=1, site=SITE, node_uuid=NODE))
            db.add(Line(id=1, user_id=1, name="test"))
            db.add(PathRevision(id=1, line_id=1, path_key="main", revision=1, started_at=self.now))
            db.add_all(Hop(path_revision_id=1, asset_id=i, position=i-1, role=role)
                       for i, role in enumerate(("entry", "relay", "exit"), 1))
        self.user = User(id=1, is_admin=True)

        def session():
            with Session(self.engine) as db:
                yield db

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = session
        app.dependency_overrides[get_current_admin] = lambda: self.user
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        site = patch.object(komari, "site", return_value=SITE)
        site.start()
        self.addCleanup(site.stop)

    def test_direction_target_change_and_forbidden_path(self):
        task = {"id": 4, "clients": [NODE], "target": "192.0.2.2:443", "type": "tcp", "interval": 60}
        body = {"source_id": 1, "target_id": 2, "task_id": 4, "confirmed_history": True}
        with patch.object(komari, "task_list", return_value=[task]), patch.object(komari, "history", return_value={"records": [{
            "time": (utcnow() - timedelta(minutes=1)).isoformat(), "client": NODE, "task_id": 4, "value": 23,
        }]}):
            response = self.client.put("/komari/paths/1/edge", json=body)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(self.client.get("/komari/paths/1/edge?source_id=1&target_id=2").json()["sample_p95"], 23)
            self.assertEqual(self.client.get("/komari/paths/1/edge?source_id=2&target_id=1").json()["reason"], "unmapped")
            with Session(self.engine) as db, db.begin():
                db.get(InstanceSetting, 2).external_host = "192.0.2.55"
            self.assertEqual(self.client.get("/komari/paths/1/edge?source_id=1&target_id=2").json()["reason"], "mapping_changed")
            self.assertEqual(self.client.put("/komari/paths/1/edge", json=dict(body, target_id=4)).status_code, 422)
        self.user.id = 2
        self.assertEqual(self.client.get("/komari/paths/1/edge?source_id=1&target_id=2").status_code, 404)

    def test_partial_failure_preserves_last_sample(self):
        sample = {"uuid": NODE, "updated_at": (utcnow()-timedelta(seconds=5)).isoformat(), "cpu": {"usage": 10}}
        with Session(self.engine) as db, patch.object(komari, "get", return_value=[sample]):
            self.assertEqual(refresh_asset(db, self.user, 1)[0], "succeeded")
        with Session(self.engine) as db, patch.object(komari, "get", side_effect=komari.KomariError("upstream_unavailable")):
            self.assertEqual(refresh_asset(db, self.user, 1)[0], "failed")
        result = self.client.get("/komari/bindings").json()["1"]
        self.assertEqual(result["metrics"]["cpu_pct"], 10)
        self.assertEqual(result["status"], "stale")
