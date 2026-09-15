import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import OperationLog, SniEntry, User
from app.routers import instances, integrations
from app.schemas import V2NodeBatchDelete, V2NodeUpdate
from app.services import consistency, sni_library


def _reality_node(node_id, **overrides):
    # Same shape as xiaov2board.list_nodes(): type/id/protocol/tls/tls_settings.
    node = {
        "id": node_id,
        "type": "v2node",
        "name": f"node-{node_id}",
        "host": "203.0.113.9",
        "port": 443,
        "show": 1,
        "tags": [],
        "protocol": "vless",
        "tls": 2,
        "tls_settings": {"server_name": f"sni{node_id}.example.com", "dest": f"sni{node_id}.example.com"},
    }
    node.update(overrides)
    return node


class SniReleaseTestBase(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()
        self.db.add(User(id=1, username="admin", password_hash="hash", is_admin=True))
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def _bound(self, entry_id, node_id, node_type="v2node"):
        entry = SniEntry(
            id=entry_id,
            user_id=1,
            domain=f"sni{node_id}.example.com",
            note="测试",
            bound_node_type=node_type,
            bound_node_id=node_id,
        )
        self.db.add(entry)
        self.db.commit()
        return entry

    def _binding(self, entry_id):
        entry = self.db.get(SniEntry, entry_id)
        self.db.refresh(entry)
        return entry.bound_node_type, entry.bound_node_id

    def _release_logs(self):
        return [
            log.message
            for log in self.db.query(OperationLog)
            .filter(OperationLog.action == "release_sni_binding")
            .order_by(OperationLog.id)
        ]


class ReleaseStaleBindingsTest(SniReleaseTestBase):
    def test_missing_node_is_released_and_logged(self):
        self._bound(1, 12)
        self._bound(2, 8)

        released = sni_library.release_stale_bindings(self.db, [_reality_node(8)])
        self.db.commit()

        self.assertEqual([item["sni_id"] for item in released], [1])
        self.assertEqual(self._binding(1), (None, None))
        self.assertEqual(self._binding(2), ("v2node", 8))
        self.assertEqual(self._release_logs(), ["自动释放：v2node#12 已不存在"])

    def test_node_no_longer_vless_reality_is_released(self):
        self._bound(1, 6)
        self._bound(2, 5)
        nodes = [
            _reality_node(6, protocol="hysteria2", tls=1),
            _reality_node(5, tls="1"),
        ]

        sni_library.release_stale_bindings(self.db, nodes)
        self.db.commit()

        self.assertEqual(self._binding(1), (None, None))
        self.assertEqual(self._binding(2), (None, None))
        self.assertIn("v2node#6 当前为 hysteria2/tls=1，不再是 VLESS+REALITY", self._release_logs()[0])

    def test_server_name_drift_or_disabled_node_is_not_released(self):
        self._bound(1, 4)
        nodes = [_reality_node(4, tls="2", show=0, tls_settings={"server_name": "other.example.com"})]

        released = sni_library.release_stale_bindings(self.db, nodes)

        self.assertEqual(released, [])
        self.assertEqual(self._binding(1), ("v2node", 4))

    def test_empty_panel_list_releases_nothing(self):
        self._bound(1, 4)
        self._bound(2, 8)

        self.assertEqual(sni_library.release_stale_bindings(self.db, []), [])
        self.assertEqual(self._binding(1), ("v2node", 4))
        self.assertEqual(self._binding(2), ("v2node", 8))
        self.assertEqual(self._release_logs(), [])

    def test_only_node_limits_the_check(self):
        self._bound(1, 6)
        self._bound(2, 12)

        sni_library.release_stale_bindings(
            self.db, [_reality_node(6, protocol="hysteria2", tls=1)], only_node=("v2node", 6)
        )
        self.db.commit()

        self.assertEqual(self._binding(1), (None, None))
        self.assertEqual(self._binding(2), ("v2node", 12))


class NodeDeleteReleaseTest(SniReleaseTestBase):
    @patch.object(integrations.xiaov2board, "delete_node", return_value={"deleted": True})
    def test_single_delete_releases_binding(self, _delete_node):
        self._bound(1, 12)
        self._bound(2, 8)

        integrations.delete_xiaov2board_v2node(12, user=SimpleNamespace(id=1), db=self.db)

        self.assertEqual(self._binding(1), (None, None))
        self.assertEqual(self._binding(2), ("v2node", 8))
        self.assertEqual(self._release_logs(), ["自动释放：v2node#12 节点已删除"])

    @patch.object(integrations.xiaov2board, "delete_node")
    def test_failed_single_delete_keeps_binding(self, delete_node):
        delete_node.side_effect = integrations.xiaov2board.Xiaov2boardError("panel down")
        self._bound(1, 12)

        with self.assertRaises(integrations.HTTPException):
            integrations.delete_xiaov2board_v2node(12, user=SimpleNamespace(id=1), db=self.db)

        self.assertEqual(self._binding(1), ("v2node", 12))

    @patch.object(integrations.xiaov2board, "delete_node")
    def test_batch_delete_releases_only_successful_deletes(self, delete_node):
        delete_node.side_effect = [{"deleted": True}, RuntimeError("panel rejected"), {"deleted": True}]
        for entry_id, node_id in ((1, 11), (2, 12), (3, 13)):
            self._bound(entry_id, node_id)

        result = integrations.batch_delete_xiaov2board_v2nodes(
            V2NodeBatchDelete(ids=[11, 12, 13]), user=SimpleNamespace(id=1), db=self.db
        )

        self.assertEqual(result["succeeded"], [11, 13])
        self.assertEqual(self._binding(1), (None, None))
        self.assertEqual(self._binding(2), ("v2node", 12))
        self.assertEqual(self._binding(3), (None, None))


class NodeUpdateReleaseTest(SniReleaseTestBase):
    @patch.object(integrations.xiaov2board, "update_node", return_value={"updated": True})
    def test_update_to_non_reality_releases_binding(self, _update_node):
        self._bound(1, 6)
        with patch.object(
            integrations.xiaov2board,
            "list_nodes",
            return_value=[_reality_node(6, protocol="hysteria2", tls=1)],
        ):
            integrations.update_xiaov2board_v2node(
                6, V2NodeUpdate(name="renamed"), user=SimpleNamespace(id=1), db=self.db
            )

        self.assertEqual(self._binding(1), (None, None))

    @patch.object(integrations.xiaov2board, "update_node", return_value={"updated": True})
    def test_list_failure_after_update_keeps_success_and_binding(self, _update_node):
        self._bound(1, 6)
        with patch.object(
            integrations.xiaov2board, "list_nodes", side_effect=RuntimeError("panel timeout")
        ):
            result = integrations.update_xiaov2board_v2node(
                6, V2NodeUpdate(name="renamed"), user=SimpleNamespace(id=1), db=self.db
            )

        self.assertEqual(result["message"], "v2node 已更新")
        self.assertEqual(self._binding(1), ("v2node", 6))


class InstanceDeleteReleaseTest(SniReleaseTestBase):
    async def _delete(self, panel_action, **patches):
        setting = SimpleNamespace(
            xiaov2board_node_id=12, xiaov2board_node_type="v2node", root_password_enc="x"
        )
        lock = MagicMock()
        lock.acquire.return_value = True
        credential = SimpleNamespace(id=2)
        with (
            patch.object(instances, "_reject_external_aws_operation"),
            patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
            patch.object(instances, "instance_operation_lock", return_value=lock),
            patch.object(instances, "get_setting", return_value=setting),
            patch.object(instances.ls, "delete_instance_and_static_ips", return_value={"message": "实例已删除"}),
            patch.object(instances.instance_cache, "remove_instance"),
            patch.object(instances, "_log"),
            patch.object(self.db, "delete"),
            patch.object(instances.xiaov2board, "delete_node", **patches.get("delete_node", {})),
            patch.object(instances.xiaov2board, "set_node_enabled"),
        ):
            return await instances.delete_instance(
                "ap-northeast-1", "jp", credential_id=None, panel_action=panel_action,
                user=SimpleNamespace(id=1), db=self.db,
            )

    def _run(self, coro):
        import asyncio

        return asyncio.run(coro)

    def test_panel_delete_releases_binding(self):
        self._bound(1, 12)
        self._run(self._delete("delete", delete_node={"return_value": {"deleted": True}}))
        self.assertEqual(self._binding(1), (None, None))

    def test_panel_disable_keeps_binding(self):
        self._bound(1, 12)
        self._run(self._delete("disable"))
        self.assertEqual(self._binding(1), ("v2node", 12))

    def test_failed_panel_delete_keeps_binding(self):
        self._bound(1, 12)
        result = self._run(self._delete("delete", delete_node={"side_effect": RuntimeError("panel down")}))
        self.assertIn("面板节点清理失败", result.message)
        self.assertEqual(self._binding(1), ("v2node", 12))


class ConsistencyReleaseTest(SniReleaseTestBase):
    def test_audit_releases_stale_binding_and_skips_its_finding(self):
        self._bound(1, 6)
        self._bound(2, 8)
        with patch.object(consistency.notifications, "send_notification"):
            result = consistency.run_consistency_check(
                db=self.db,
                panel_nodes=[
                    _reality_node(6, protocol="hysteria2", tls=1),
                    _reality_node(8),
                ],
            )

        self.assertEqual(self._binding(1), (None, None))
        self.assertEqual(self._binding(2), ("v2node", 8))
        self.assertNotIn("sni_server_name_mismatch", result["by_type"])

    def test_audit_snapshot_failure_releases_nothing(self):
        self._bound(1, 6)
        with patch.object(consistency.xiaov2board, "list_nodes", side_effect=RuntimeError("panel down")):
            with self.assertRaises(RuntimeError):
                consistency.run_consistency_check(db=self.db)

        self.assertEqual(self._binding(1), ("v2node", 6))
        self.assertEqual(self._release_logs(), [])


if __name__ == "__main__":
    unittest.main()
