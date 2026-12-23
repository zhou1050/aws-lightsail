import json
import unittest
from unittest.mock import patch
from datetime import timedelta
from types import SimpleNamespace

from fastapi import Response
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.asset_models import Asset
from app.database import Base
from app.health_models import HealthIncident, HealthMaintenance
from app.models import InstanceSetting, User, utcnow
from app.routers.health_center import evaluate, overview
from app.services import health


class HealthCenterTest(unittest.TestCase):
    def test_fault_sources_staleness_and_recovery_evidence(self):
        now = utcnow()
        profile = SimpleNamespace(checked_at=now, tls_json="[{}]", summary_json=json.dumps({
            "ssh": "ok", "units": [{"state": "failed", "log_categories": {"auth": 1, "limit": 1, "oom": 1, "clock": 2}}],
            "certificates": [{"status": "expired"}],
        }))
        monitor = SimpleNamespace(metrics={"sample_at": now.isoformat(), "disk_used": 100, "disk_total": 100},
                                  error=None)
        checks = health.observations(now, profile, monitor)
        for category in ("service", "certificate"):
            self.assertEqual(checks[category]["state"], "confirmed")
        for category in ("disk", "log_auth", "log_limit", "log_oom", "log_clock"):
            self.assertEqual(checks[category]["state"], "suspected")
        self.assertEqual(health.observations(now + timedelta(hours=1), profile, monitor)["disk"]["state"], "stale")
        profile.summary_json = '{"ssh":"error"}'
        self.assertEqual(health.observations(now, profile)["ssh"]["state"], "confirmed")
        self.assertEqual(health.observations(now, profile)["service"]["state"], "unknown")

    def test_incident_dedup_maintenance_and_recovery(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        now = utcnow()
        with Session(engine) as db, db.begin():
            db.add(Asset(id=1, user_id=1, setting_id=1, setting_created_at=now,
                         source="external", name="fixture", region="fixture"))
            db.flush()
            db.add(HealthMaintenance(asset_id=1, until=now + timedelta(hours=1)))
            db.flush()
            for state in ("confirmed", "confirmed", "stale", "unknown"):
                health.reconcile(db, 1, {"ssh": {"state": state, "source": "ssh"}}, now)
                db.flush()
            rows = db.scalars(select(HealthIncident)).all()
            self.assertEqual(len(rows), 1)
            self.assertTrue(rows[0].muted)
            self.assertIsNone(rows[0].resolved_at)
            for _ in range(2):
                health.reconcile(db, 1, {"ssh": {"state": "healthy", "source": "ssh"}}, now)
                db.flush()
            self.assertEqual(len(db.scalars(select(HealthIncident)).all()), 1)
            self.assertTrue(rows[0].recovery_muted)
            self.assertIsNotNone(rows[0].resolved_at)
            db.delete(db.get(HealthMaintenance, 1))
            db.flush()
            for state, expected in (("confirmed", [("ssh", "opened")]), ("confirmed", []),
                                    ("healthy", [("ssh", "resolved")]), ("healthy", [])):
                self.assertEqual(health.reconcile(db, 1, {"ssh": {"state": state, "source": "ssh"}}, now), expected)
                db.flush()

    @patch('app.services.komari.credentials', return_value=('', ''))
    def test_inventory_owner_scope_and_evaluation(self, _credentials):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        now = utcnow()
        with Session(engine) as db:
            db.add(InstanceSetting(id=1, user_id=1, region="fixture", instance_name="fixture", created_at=now))
            db.add(Asset(id=1, user_id=1, setting_id=1, setting_created_at=now,
                         source="external", name="fixture", region="fixture"))
            db.commit()
            self.assertEqual(evaluate(User(id=1), db)["evaluated"], 1)
            self.assertEqual(overview(Response(), User(id=1), db)["assets"][0]["checks"]["ssh"]["state"], "unconfigured")
            self.assertEqual(overview(Response(), User(id=2), db)["assets"], [])

            for i in range(202):
                db.add(HealthIncident(asset_id=1, category="ssh", evidence={}, opened_at=now,
                                      last_seen_at=now, resolved_at=now if i else None, muted=False))
            db.commit()
            incidents = overview(Response(), User(id=1), db)["incidents"]
            self.assertEqual(len(incidents), 201)
            self.assertIsNone(incidents[0]["resolved_at"])
            self.assertEqual(overview(Response(), User(id=2), db)["incidents"], [])
