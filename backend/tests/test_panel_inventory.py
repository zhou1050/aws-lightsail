import unittest

import httpx
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException, Response
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import InstanceSetting, User
from app.routers import panel_inventory as panel
from app.services import xiaov2board, xiaov2board_cache
from app.services.xiaov2board import Xiaov2boardError


class PanelInventoryTest(unittest.TestCase):
    def test_sync_keeps_typed_identity_and_legacy_binding(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        config = SimpleNamespace(configured=True, base_url="https://fixture.example", admin_path="fixture")
        rows = [{"type": "v2node", "id": 1, "group_id": ["2", 3], "private_key": "fixture-secret", "show": 0, "port": "443", "server_port": 8443},
                {"type": "trojan", "id": 1, "name": "test", "parent_id": 1}]
        with Session(engine) as db, patch.object(panel.xiaov2board, "runtime_config", return_value=config), patch.object(
            panel.xiaov2board, "list_nodes", return_value=rows
        ) as read, patch.object(xiaov2board, "list_group_names", return_value={2: "试用"}):
            user = User(id=1)
            db.add(InstanceSetting(id=1, user_id=1, instance_name="test", region="test",
                                   xiaov2board_node_type="v2node", xiaov2board_node_id=1))
            db.commit()
            self.assertEqual(panel.sync(user, db), {"received": 2})
            self.assertEqual(panel.sync(user, db), {"received": 2})
            view = panel.inventory(Response(), user, db)
            self.assertEqual(view["nodes"][0]["groups"], [2, 3])
            self.assertEqual(view["nodes"][0]["group_names"], {"2": "试用"})
            self.assertEqual(view["nodes"][0]["children"], [])
            self.assertFalse(view["nodes"][0]["visible"])
            self.assertEqual(view["nodes"][0]["server_port"], 8443)
            self.assertEqual(view["nodes"][0]["inspections"][0]["ssh"], "unconfigured")
            self.assertEqual(view["nodes"][0]["legacy_settings"], [1])
            self.assertEqual(view["nodes"][1]["legacy_settings"], [])
            self.assertNotIn("fixture-secret", str(view))
            self.assertEqual(panel.inventory(Response(), User(id=2), db)["nodes"], [])
            read.side_effect = Xiaov2boardError("rate limited")
            with self.assertRaises(HTTPException) as error:
                panel.sync(user, db)
            self.assertEqual(error.exception.status_code, 502)
            self.assertEqual(len(panel.inventory(Response(), user, db)["nodes"]), 2)
            read.side_effect = None
            read.return_value = rows[1:]
            panel.sync(user, db)
            self.assertEqual(panel.inventory(Response(), user, db)["unconfirmed"][0]["type"], "v2node")
            self.assertEqual(db.get(InstanceSetting, 1).xiaov2board_node_id, 1)
            config.base_url = "https://different.example"
            self.assertTrue(panel.inventory(Response(), user, db)["panel_changed"])

    def test_sync_only_reads_nodes_after_authentication_refresh(self):
        config = xiaov2board.RuntimeConfig(enabled=True, base_url="https://fixture.example",
                                           admin_path="admin", email="fixture@example.test",
                                           password="fixture", verify_ssl=True, source="fixture")
        calls = []

        def respond(request):
            calls.append((request.method, request.url.path))
            if request.method == "POST":
                self.assertEqual(request.url.path, "/api/v1/passport/auth/login")
                return httpx.Response(200, json={"data": {"auth_data": "fixture-auth"}})
            if request.url.path.endswith("/server/group/fetch"):
                return httpx.Response(200, json={"data": [{"id": 2, "name": "试用"}]})
            self.assertEqual(request.url.path, "/api/v1/admin/server/manage/getNodes")
            if len(calls) == 2:
                return httpx.Response(401)
            return httpx.Response(200, json={"data": [{"id": 1, "type": "v2node"}]})

        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        self.addCleanup(xiaov2board_cache.clear)
        xiaov2board_cache.clear()
        Base.metadata.create_all(engine)
        client_factory = httpx.Client
        with Session(engine) as db, patch.object(
            xiaov2board, "runtime_config", return_value=config
        ), patch.object(xiaov2board.httpx, "Client", side_effect=lambda **_: client_factory(transport=httpx.MockTransport(respond))):
            self.assertEqual(panel.sync(User(id=1), db), {"received": 1})
        self.assertEqual([method for method, _ in calls], ["POST", "GET", "POST", "GET", "GET"])
