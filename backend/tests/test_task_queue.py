import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.asset_models import Asset
from app.database import Base, get_db
from app.deps import get_current_admin
from app.models import InstanceSetting, ServerOpsProfile, User, utcnow
from app.routers import tasks
from app.services.task_queue import claim_next, finish, renew
from app.task_models import TaskItem


class TaskQueueTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.engine = create_engine("sqlite:///" + str(Path(tmp.name, "queue.db")))
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(self.engine)
        with self.sessions.begin() as db:
            db.add_all(Asset(id=i, user_id=1 if i < 6 else 2, setting_id=i,
                             setting_created_at=utcnow(), source="external", name=str(i), region="test")
                       for i in range(1, 7))
        self.user_id = 1
        app = FastAPI()
        app.include_router(tasks.router)

        def session():
            with self.sessions() as db:
                yield db

        app.dependency_overrides[get_db] = session
        app.dependency_overrides[get_current_admin] = lambda: User(id=self.user_id, is_admin=True)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def post(self, key, ids):
        return self.client.post("/tasks", json={"kind": "asset_report", "request_key": key, "target_ids": ids})

    def test_dedup_ownership_retry_and_export(self):
        first = self.post("request01", [1, 2, 2])
        self.assertEqual(first.status_code, 200, first.text)
        job_id = first.json()["id"]
        self.assertEqual(self.post("request01", [2, 1]).json()["id"], job_id)
        self.assertEqual(self.post("request01", [3]).status_code, 409)
        self.assertEqual(self.post("request02", [6]).status_code, 404)
        first, second = claim_next(self.sessions), claim_next(self.sessions)
        finish(self.sessions, first, "failed", "busy", retryable=True)
        finish(self.sessions, second, "succeeded", result={"legacy_present": True})
        retry = self.client.post(f"/tasks/{job_id}/retry", json={"request_key": "retry0001"})
        self.assertEqual(retry.status_code, 200, retry.text)
        child = self.client.get(f"/tasks/{retry.json()['id']}").json()
        self.assertEqual([item["target_id"] for item in child["items"]], [1])
        self.assertEqual(self.client.post(f"/tasks/{job_id}/retry", json={"request_key": "retry0001"}).json(), retry.json())
        exported = self.client.get(f"/tasks/{job_id}/export")
        self.assertIn("attachment", exported.headers["Content-Disposition"])
        self.assertNotIn("claim_token", exported.text)
        self.user_id = 2
        self.assertEqual(self.client.get("/tasks").json(), [])
        self.assertEqual(self.client.get(f"/tasks/{job_id}/export").status_code, 404)

    def test_parallel_claims_leases_restart_and_cancel(self):
        first = self.post("request01", [1, 2, 3, 4, 5]).json()["id"]
        second = self.post("request02", [1]).json()["id"]
        with ThreadPoolExecutor(max_workers=8) as pool:
            attempts = list(pool.map(lambda _: claim_next(self.sessions), range(8)))
        claims = [claim for claim in attempts if claim]
        self.assertEqual(len(claims), 4)
        self.assertEqual(len({claim.item_id for claim in claims}), 4)
        self.assertEqual(self.client.post(f"/tasks/{first}/cancel").status_code, 200)
        zero = next(claim for claim in claims if claim.target_id == 1)
        renew(self.sessions, [zero])
        with self.sessions.begin() as db:
            db.get(TaskItem, zero.item_id).lease_until = utcnow() - timedelta(seconds=1)
        resumed = claim_next(sessionmaker(self.engine))
        self.assertEqual(resumed.target_id, 1)
        self.assertEqual(self.client.get(f"/tasks/{second}").json()["counts"], {"running": 1})
        finish(self.sessions, zero, "succeeded")
        result = self.client.get(f"/tasks/{first}").json()
        self.assertEqual(result["counts"], {"cancelled": 1, "running": 3, "unknown": 1})
        self.assertFalse(next(item for item in result["items"] if item["id"] == zero.item_id)["retryable"])

    def test_batch_diagnose_scope_dedup_and_partial_failure(self):
        with self.sessions.begin() as db:
            db.add(User(id=1, username="admin", password_hash="fixture", is_admin=True))
            db.flush()
            for i in (1, 2, 3):
                db.add(InstanceSetting(id=i, user_id=2 if i == 3 else 1, instance_name=str(i), region="test"))
                db.flush()
                db.add(ServerOpsProfile(id=i, setting_id=i, enrolled_host="example.test", ssh_user="root",
                                        ssh_port=22, fingerprint="fixture", aws_auth="saved"))
        body = {"kind": "diagnose", "request_key": "batch-001", "target_ids": [1, 3]}
        self.assertEqual(self.client.post("/tasks", json=body).status_code, 404)
        body["target_ids"] = [2, 1, 1]
        job = self.client.post("/tasks", json=body).json()
        self.assertEqual(self.client.post("/tasks", json=body).json(), job)
        with patch.object(tasks, "SessionLocal", self.sessions), patch.object(
            tasks.server_ops, "execute", side_effect=[{"ssh": "ok", "units": [{}]}, {"ssh": "error"}]
        ):
            for _ in range(2):
                claim = claim_next(self.sessions)
                finish(self.sessions, claim, *tasks.execute_job(claim))
        detail = self.client.get("/tasks/" + str(job["id"])).json()
        self.assertEqual(detail["counts"], {"succeeded": 1, "failed": 1})
        self.assertEqual({i["target_id"] for i in detail["items"]}, {1, 2})

    def test_handler_disconnect_redaction_and_revoked_permissions(self):
        from app.services.task_queue import Claim

        with self.sessions.begin() as db:
            db.add(User(id=1, username="owner", password_hash="fixture", is_admin=True))
            db.flush()
            db.add(InstanceSetting(id=1, user_id=1, instance_name="test", region="test"))
            db.flush()
            db.add(ServerOpsProfile(id=1, setting_id=1, enrolled_host="example.test", ssh_user="root",
                                    ssh_port=22, fingerprint="fixture", aws_auth="saved"))
        claim = Claim(1, "token", 1, "diagnose", 1)
        with patch.object(tasks, "SessionLocal", self.sessions), patch.object(
            tasks.server_ops, "execute", return_value={"ssh": "error", "error": "fixture-secret"},
        ) as execute:
            self.assertEqual(tasks.execute_job(claim), ("failed", "ssh_check_failed", None, True))
            self.assertFalse(execute.call_args.kwargs["notify"])
        with self.sessions.begin() as db:
            db.get(User, 1).is_admin = False
        with patch.object(tasks, "SessionLocal", self.sessions):
            self.assertEqual(tasks.execute_job(claim), ("failed", "permission_revoked", None, False))


    def test_maintenance_window_survives_worker_restart_and_expires(self):
        now = utcnow()
        with self.sessions.begin() as db:
            db.add(InstanceSetting(id=20, user_id=1, instance_name="fixture", region="fixture"))
            db.flush()
            db.add(ServerOpsProfile(id=20, setting_id=20, enrolled_host="fixture", ssh_port=22,
                                    ssh_user="fixture", fingerprint="fixture", aws_auth="saved"))
        body = {"kind": "maintenance_check", "request_key": "schedule1", "target_ids": [20],
                "opens_at": (now + timedelta(minutes=1)).isoformat(),
                "closes_at": (now + timedelta(minutes=2)).isoformat()}
        response = self.client.post("/tasks", json=body)
        self.assertEqual(response.status_code, 200, response.text)
        job = response.json()["id"]
        self.assertEqual(self.client.post("/tasks", json=body).json()["id"], job)
        self.assertEqual(self.client.post("/tasks", json=dict(body, opens_at=None)).status_code, 422)
        self.assertIsNone(claim_next(self.sessions))
        second = self.client.post("/tasks", json=dict(body, request_key="schedule2")).json()["id"]
        with patch("app.services.task_queue.utcnow", return_value=now + timedelta(seconds=90)):
            item = claim_next(sessionmaker(self.engine))
            self.assertEqual(item.target_id, 20)
            self.assertIsNone(claim_next(self.sessions))
        with patch("app.services.task_queue.utcnow", return_value=now + timedelta(seconds=121)):
            self.assertIsNone(claim_next(self.sessions))
        result = self.client.get(f"/tasks/{second}").json()
        self.assertEqual(result["items"][0]["code"], "window_expired")
        self.assertTrue(result["opens_at"].endswith(("+00:00", "Z")))
