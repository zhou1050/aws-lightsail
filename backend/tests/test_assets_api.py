import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.deps import get_current_admin
from app.models import InstanceSetting, User
from app.routers.assets import router


class AssetsApiTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)

        @event.listens_for(self.engine, "connect")
        def foreign_keys(conn, _):
            conn.execute("PRAGMA foreign_keys=ON")

        Base.metadata.create_all(self.engine)
        self.addCleanup(self.engine.dispose)
        with Session(self.engine) as db, db.begin():
            db.add_all(User(id=i, username=str(i), password_hash="fixture") for i in (1, 2))
            db.flush()
            db.add_all(InstanceSetting(id=i, user_id=1 if i < 5 else 2, region="test",
                                       instance_name=str(i), external_host=f"192.0.2.{i}") for i in range(1, 6))
        app = FastAPI()
        app.include_router(router)
        self.user_id = 1

        def session():
            with Session(self.engine) as db:
                yield db

        app.dependency_overrides[get_db] = session
        app.dependency_overrides[get_current_admin] = lambda: User(id=self.user_id, is_admin=True)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_sync_role_path_revision_and_ownership(self):
        self.assertEqual(self.client.post("/assets/sync").json()["added"], 4)
        self.assertEqual(self.client.post("/assets/sync").json()["added"], 0)
        inventory = self.client.get("/assets").json()
        ids = [row["asset_id"] for row in inventory["assets"]]
        self.assertEqual(len(ids), 4)
        self.assertEqual(len(inventory["assets"][0]["address_history"]), 1)
        for asset_id, roles in zip(ids, [["entry", "relay"], ["relay"], ["relay"], ["exit"]]):
            reply = self.client.put(f"/assets/{asset_id}/details",
                                    json={"roles": roles, "tags": ["blue", " blue "], "monthly_cost": "5.00", "currency": "USD"})
            self.assertEqual(reply.status_code, 200, reply.text)
        body = {"line_name": "line", "path_key": "main", "asset_ids": ids, "expected_revision": 0}
        self.assertEqual(self.client.post("/assets/paths", json=body).json()["revision"], 1)
        alternate = dict(body, path_key="alternate", asset_ids=[ids[0], ids[2], ids[3]])
        self.assertEqual(self.client.post("/assets/paths", json=alternate).json()["revision"], 1)
        self.assertEqual(self.client.post("/assets/paths", json=body).status_code, 409)
        revised = dict(body, asset_ids=[ids[0], ids[2], ids[1], ids[3]], expected_revision=1)
        self.assertEqual(self.client.post("/assets/paths", json=revised).json()["revision"], 2)
        self.assertEqual(self.client.put(f"/assets/{ids[0]}/details", json={"roles": ["relay"]}).status_code, 409)
        duplicate = dict(body, path_key="loop", asset_ids=[ids[0], ids[0], ids[3]])
        self.assertEqual(self.client.post("/assets/paths", json=duplicate).status_code, 422)
        result = self.client.get("/assets").json()
        self.assertEqual(result["assets"][0]["details"]["tags"], ["blue"])
        self.assertEqual([(p["revision"], p["active"]) for p in result["paths"] if p["path_key"] == "main"],
                         [(2, True), (1, False)])
        self.user_id = 2
        self.assertEqual(self.client.get("/assets").json(), {"assets": [], "paths": []})
        self.assertEqual(self.client.put(f"/assets/{ids[0]}/details", json={}).status_code, 404)
        self.assertEqual(self.client.post("/assets/paths", json=body).status_code, 422)

    def test_address_change_remains_history(self):
        self.client.post("/assets/sync")
        with Session(self.engine) as db, db.begin():
            db.get(InstanceSetting, 1).external_host = "192.0.2.99"
        self.client.post("/assets/sync")
        row = self.client.get("/assets").json()["assets"][0]
        self.assertEqual(row["address"], "192.0.2.99")
        self.assertEqual([item["address"] for item in row["address_history"]], ["192.0.2.99", "192.0.2.1"])
