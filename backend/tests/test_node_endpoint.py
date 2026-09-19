import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

from app.routers import instances
from app.services import ip_monitor, node_endpoint
from app.services.node_endpoint import EndpointPlan, NodeEndpointError

# Shapes follow the real contracts: list_nodes() rows carry type/id/host, and
# dnsmgr record rows carry RecordId/Name/Type/Value (see dnsmgr.list_records).
_BINDING = {"domain_id": 3, "domain_name": "example.com", "record_name": "hk1", "host": "hk1.example.com"}


def _node(host):
    return [{"id": 7, "type": "v2node", "host": host}]


def _record(value="198.51.100.8", record_id="r7"):
    return {"RecordId": record_id, "Name": "hk1", "Type": "A", "Value": value}


class PlanIpChangeTest(unittest.TestCase):
    def test_ip_host_rewrites_panel_host(self):
        with (
            patch.object(node_endpoint.xiaov2board, "list_nodes", return_value=_node("198.51.100.8")),
            patch.object(node_endpoint.dnsmgr, "split_fqdn") as split,
            patch.object(node_endpoint.xiaov2board, "sync_node_ip", return_value={"id": 7}) as sync,
        ):
            plan = node_endpoint.plan_ip_change("v2node", 7, "198.51.100.8")
            node_endpoint.apply_ip_change(plan, "203.0.113.20")

        self.assertEqual(plan.mode, "panel")
        split.assert_not_called()
        sync.assert_called_once_with("v2node", 7, "203.0.113.20")

    def test_domain_host_moves_only_its_a_record_and_rolls_back(self):
        with (
            patch.object(node_endpoint.xiaov2board, "list_nodes", return_value=_node("hk1.example.com")),
            patch.object(node_endpoint.dnsmgr, "is_configured", return_value=True),
            patch.object(node_endpoint.dnsmgr, "split_fqdn", return_value=_BINDING),
            patch.object(
                node_endpoint.dnsmgr,
                "existing_a_records",
                side_effect=[[_record()], [_record("203.0.113.20")]],
            ),
            patch.object(node_endpoint.dnsmgr, "update_record", return_value={"old_value": "198.51.100.8"}) as update,
            patch.object(node_endpoint.dnsmgr, "ensure_record_points_to_ip", return_value={"created": False}) as ensure,
            patch.object(node_endpoint.xiaov2board, "sync_node_ip") as sync,
        ):
            plan = node_endpoint.plan_ip_change("v2node", 7, "198.51.100.8")
            result = node_endpoint.apply_ip_change(plan, "203.0.113.20", port=None)
            node_endpoint.rollback_ip_change(plan, "198.51.100.8")

        self.assertEqual((plan.mode, plan.domain_id, plan.record_id), ("dns", 3, "r7"))
        self.assertEqual(result["mode"], "dns")
        update.assert_called_once_with(3, "r7", "203.0.113.20")
        ensure.assert_called_once_with("hk1.example.com", "198.51.100.8")
        sync.assert_not_called()

    def test_domain_host_that_cannot_move_safely_is_refused(self):
        from app.services import dnsmgr

        cases = [
            ({"is_configured": False}, "dnsmgr 未启用"),
            ({"split_fqdn": dnsmgr.DnsmgrError("目标主机名 hk1.example.com 不属于 dnsmgr 已管理的任何域名")}, "不属于 dnsmgr"),
            ({"records": [_record(), _record(record_id="r8")]}, "多条 A 记录"),
        ]
        for overrides, expected in cases:
            with self.subTest(expected=expected):
                split_patch = (
                    {"side_effect": overrides["split_fqdn"]}
                    if "split_fqdn" in overrides
                    else {"return_value": _BINDING}
                )
                with (
                    patch.object(node_endpoint.xiaov2board, "list_nodes", return_value=_node("hk1.example.com")),
                    patch.object(node_endpoint.dnsmgr, "is_configured", return_value=overrides.get("is_configured", True)),
                    patch.object(node_endpoint.dnsmgr, "split_fqdn", **split_patch),
                    patch.object(node_endpoint.dnsmgr, "existing_a_records", return_value=overrides.get("records", [_record()])),
                ):
                    with self.assertRaises(NodeEndpointError) as raised:
                        node_endpoint.plan_ip_change("v2node", 7, "198.51.100.8")
                self.assertIn("为避免把域名改成 IP，本次不换 IP", str(raised.exception))
                self.assertIn(expected, str(raised.exception))

    def test_aws_address_wins_over_whatever_the_record_holds(self):
        # The AWS-reported IP is authoritative: a record pointing elsewhere is repointed.
        with (
            patch.object(node_endpoint.xiaov2board, "list_nodes", return_value=_node("hk1.example.com")),
            patch.object(node_endpoint.dnsmgr, "is_configured", return_value=True),
            patch.object(node_endpoint.dnsmgr, "split_fqdn", return_value=_BINDING),
            patch.object(
                node_endpoint.dnsmgr,
                "existing_a_records",
                side_effect=[[_record(value="192.0.2.99")], [_record("203.0.113.20")]],
            ),
            patch.object(node_endpoint.dnsmgr, "update_record", return_value={"old_value": "192.0.2.99"}) as update,
        ):
            plan = node_endpoint.plan_ip_change("v2node", 7, "198.51.100.8")
            node_endpoint.apply_ip_change(plan, "203.0.113.20")

        self.assertEqual(plan.mode, "dns")
        update.assert_called_once_with(3, "r7", "203.0.113.20")

    def test_missing_record_is_created_and_rollback_points_back_to_old_ip(self):
        with (
            patch.object(node_endpoint.xiaov2board, "list_nodes", return_value=_node("hk1.example.com")),
            patch.object(node_endpoint.dnsmgr, "is_configured", return_value=True),
            patch.object(node_endpoint.dnsmgr, "split_fqdn", return_value=_BINDING),
            patch.object(
                node_endpoint.dnsmgr,
                "existing_a_records",
                side_effect=[[], [_record("203.0.113.20")]],
            ),
            patch.object(
                node_endpoint.sni_library,
                "resolve_public_addresses",
                side_effect=node_endpoint.sni_library.SniLibraryError("公共 DNS 解析失败: A 状态码 3"),
            ),
            patch.object(node_endpoint.dnsmgr, "ensure_record_points_to_ip", return_value={"created": True}) as ensure,
            patch.object(node_endpoint.dnsmgr, "update_record") as update,
        ):
            plan = node_endpoint.plan_ip_change("v2node", 7, "198.51.100.8")
            node_endpoint.apply_ip_change(plan, "203.0.113.20")
            node_endpoint.rollback_ip_change(plan, "198.51.100.8")

        self.assertIsNone(plan.record_id)
        self.assertEqual(ensure.call_args_list[0].args, ("hk1.example.com", "203.0.113.20"))
        self.assertEqual(ensure.call_args_list[1].args, ("hk1.example.com", "198.51.100.8"))
        update.assert_not_called()

    def test_missing_node_is_refused(self):
        with patch.object(node_endpoint.xiaov2board, "list_nodes", return_value=[]):
            with self.assertRaises(NodeEndpointError):
                node_endpoint.plan_ip_change("v2node", 7, "198.51.100.8")

    def test_public_record_dnsmgr_cannot_see_blocks_the_change_before_any_aws_call(self):
        # Observed on a real Spaceship-hosted domain: dnsmgr lists no records while public
        # DNS answers. "Create when missing" would then duplicate the real record.
        with (
            patch.object(node_endpoint.xiaov2board, "list_nodes", return_value=_node("hk1.example.com")),
            patch.object(node_endpoint.dnsmgr, "is_configured", return_value=True),
            patch.object(node_endpoint.dnsmgr, "split_fqdn", return_value=_BINDING),
            patch.object(node_endpoint.dnsmgr, "existing_a_records", return_value=[]),
            patch.object(node_endpoint.sni_library, "resolve_public_addresses", return_value=["35.88.21.195"]),
        ):
            with self.assertRaises(NodeEndpointError) as raised:
                node_endpoint.plan_ip_change("v2node", 7, "198.51.100.8")

        self.assertIn("dnsmgr 读不到 hk1.example.com 的 A 记录", str(raised.exception))
        self.assertIn("35.88.21.195", str(raised.exception))

    def test_ipv6_only_public_answer_does_not_block_creating_an_a_record(self):
        with (
            patch.object(node_endpoint.xiaov2board, "list_nodes", return_value=_node("hk1.example.com")),
            patch.object(node_endpoint.dnsmgr, "is_configured", return_value=True),
            patch.object(node_endpoint.dnsmgr, "split_fqdn", return_value=_BINDING),
            patch.object(node_endpoint.dnsmgr, "existing_a_records", return_value=[]),
            patch.object(node_endpoint.sni_library, "resolve_public_addresses", return_value=["2001:db8::1"]),
        ):
            plan = node_endpoint.plan_ip_change("v2node", 7, "198.51.100.8")

        self.assertIsNone(plan.record_id)

    def test_readback_that_does_not_hold_the_new_ip_is_an_error(self):
        with (
            patch.object(node_endpoint.xiaov2board, "list_nodes", return_value=_node("hk1.example.com")),
            patch.object(node_endpoint.dnsmgr, "is_configured", return_value=True),
            patch.object(node_endpoint.dnsmgr, "split_fqdn", return_value=_BINDING),
            patch.object(
                node_endpoint.dnsmgr,
                "existing_a_records",
                side_effect=[[_record()], [_record("198.51.100.8")]],
            ),
            patch.object(node_endpoint.dnsmgr, "update_record", return_value={"old_value": "198.51.100.8"}),
        ):
            plan = node_endpoint.plan_ip_change("v2node", 7, "198.51.100.8")
            with self.assertRaises(NodeEndpointError) as raised:
                node_endpoint.apply_ip_change(plan, "203.0.113.20")

        self.assertIn("回读", str(raised.exception))


def _setting(**overrides):
    values = dict(
        id=10, user_id=1, credential_id=2, region="ap-northeast-1", instance_name="node-1",
        monitor_enabled=True, monitor_status="healthy", monitor_last_checked_at=None, monitor_port=443,
        monitor_failures=2, monitor_failure_threshold=3, monitor_message=None, auto_change_ip=True,
        xiaov2board_node_id=7, xiaov2board_node_type="v2node", monitor_last_change_at=None,
        monitor_cooldown_minutes=360, active_entry_id=None, entry_last_failover_at=None,
        entry_failover_cooldown_minutes=10, entry_failover_max_changes_per_day=12,
        rotation_verify_failures=0,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


class MonitorEndpointTest(unittest.TestCase):
    def _run_blocked(self, previous_status):
        db = MagicMock()
        db.query.return_value.filter.return_value.first.side_effect = [
            SimpleNamespace(id=1, username="admin"), SimpleNamespace(id=2, user_id=1),
        ]
        setting = _setting(monitor_status=previous_status)
        with (
            patch.object(ip_monitor, "get_credential_keys", return_value=("ak", "sk")),
            patch.object(ip_monitor.ls, "get_instance", return_value={
                "state": "running", "public_ip": "198.51.100.8", "is_static_ip": True, "static_ip_name": "sip",
            }),
            patch.object(ip_monitor, "probe_tcp", return_value={"reachable": False, "message": "timeout"}),
            patch.object(ip_monitor, "_daily_change_count", return_value=0),
            patch.object(ip_monitor.ls, "instance_port_open", return_value=True),
            patch.object(ip_monitor.node_endpoint, "plan_ip_change", side_effect=NodeEndpointError("域名不在 dnsmgr 管理下")),
            patch.object(ip_monitor, "_rotate_with_rollback") as rotate,
            patch.object(ip_monitor.notifications, "send_notification") as notify,
        ):
            ip_monitor._check_one_impl(db, setting, [{"id": 7, "type": "v2node", "protocol": "vless", "available_status": 1}])
        return setting, rotate, notify

    def test_unsafe_domain_host_blocks_rotation_and_alerts_once(self):
        setting, rotate, notify = self._run_blocked("signal_mismatch")
        self.assertEqual(setting.monitor_status, "needs_confirmation")
        self.assertIn("未自动换 IP：域名不在 dnsmgr 管理下", setting.monitor_message)
        rotate.assert_not_called()
        notify.assert_called_once()
        self.assertEqual(notify.call_args.args[0], "auto_change_ip_blocked")

        _setting2, rotate2, notify2 = self._run_blocked("needs_confirmation")
        rotate2.assert_not_called()
        notify2.assert_not_called()

    def _rotate(self, plan, update_side_effect=None):
        lock = MagicMock()
        lock.acquire.return_value = True
        setting = _setting()
        with (
            patch.object(ip_monitor, "instance_operation_lock", return_value=lock),
            patch.object(ip_monitor.ls, "change_static_ip", return_value={
                "new_ip": "203.0.113.20", "old_static_ip_name": "old-sip", "static_ip_name": "new-sip",
            }),
            patch.object(ip_monitor, "probe_tcp", return_value={"reachable": True, "message": "ok"}),
            patch.object(node_endpoint.dnsmgr, "update_record", side_effect=update_side_effect,
                         return_value={"old_value": "198.51.100.8"}) as update,
            patch.object(node_endpoint.dnsmgr, "ensure_record_points_to_ip", return_value={"created": False}),
            patch.object(node_endpoint.dnsmgr, "existing_a_records", return_value=[_record("203.0.113.20")]),
            patch.object(ip_monitor.xiaov2board, "sync_node_ip") as sync,
            patch.object(node_endpoint.xiaov2board, "sync_node_ip") as endpoint_sync,
            patch.object(ip_monitor.ls, "release_static_ip"),
            patch.object(ip_monitor.ls, "restore_static_ip_change") as restore,
            patch.object(ip_monitor.instance_cache, "invalidate"),
            patch.object(ip_monitor.notifications, "send_notification"),
        ):
            changed = ip_monitor._rotate_with_rollback(
                MagicMock(), setting, SimpleNamespace(id=1, username="admin"), SimpleNamespace(id=2),
                "ak", "sk", "198.51.100.8", endpoint_plan=plan,
            )
        return changed, setting, update, sync, endpoint_sync, restore

    def test_rotation_moves_domain_record_and_keeps_panel_host(self):
        plan = EndpointPlan("v2node", 7, "hk1.example.com", "dns", domain_id=3, record_id="r7", old_ip="198.51.100.8")
        changed, setting, update, sync, endpoint_sync, restore = self._rotate(plan)
        self.assertTrue(changed)
        update.assert_called_once_with(3, "r7", "203.0.113.20")
        sync.assert_not_called()
        endpoint_sync.assert_not_called()
        restore.assert_not_called()
        self.assertEqual(setting.monitor_status, "dns_propagating")
        self.assertIn("hk1.example.com 的 A 记录改到新 IP", setting.monitor_message)

    def test_rotation_restores_aws_when_dns_update_fails(self):
        plan = EndpointPlan("v2node", 7, "hk1.example.com", "dns", domain_id=3, record_id="r7", old_ip="198.51.100.8")
        changed, setting, update, sync, endpoint_sync, restore = self._rotate(plan, update_side_effect=RuntimeError("签名错误"))
        self.assertFalse(changed)
        restore.assert_called_once()
        sync.assert_not_called()
        endpoint_sync.assert_not_called()
        self.assertEqual(setting.monitor_status, "error")


class ManualChangeIpEndpointTest(unittest.IsolatedAsyncioTestCase):
    def _patches(self, plan_patch):
        lock = MagicMock()
        lock.acquire.return_value = True
        return (
            patch.object(instances, "_reject_external_aws_operation"),
            patch.object(instances, "_keys", return_value=("ak", "sk", SimpleNamespace(id=2))),
            patch.object(instances, "instance_operation_lock", return_value=lock),
            patch.object(instances, "get_setting", return_value=_setting()),
            patch.object(instances.ls, "get_instance", return_value={
                "public_ip": "198.51.100.8", "is_static_ip": True, "static_ip_name": "old-sip",
            }),
            patch.object(instances.node_endpoint, "plan_ip_change", **plan_patch),
            patch.object(instances.ls, "change_static_ip", return_value={
                "instance_name": "node-1", "region": "ap-northeast-1", "message": "静态 IP 已更换",
                "old_ip": "198.51.100.8", "new_ip": "203.0.113.20",
                "old_static_ip_name": "old-sip", "static_ip_name": "new-sip",
            }),
            patch.object(instances, "_node_uses_udp", return_value=False),
            patch.object(instances, "probe_tcp", return_value={"reachable": True, "message": "ok"}),
            patch.object(instances.ls, "release_static_ip"),
            patch.object(instances.ls, "restore_static_ip_change"),
            patch.object(instances.instance_cache, "update_instance_fields"),
            patch.object(instances.instance_cache, "invalidate"),
            patch.object(instances, "_log"),
            patch.object(instances.notifications, "send_notification"),
        )

    async def test_unsafe_domain_host_refuses_before_aws_change(self):
        patches = self._patches({"side_effect": NodeEndpointError("A 记录当前指向 192.0.2.99，不是本机 IP")})
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6] as change, \
                patches[7], patches[8], patches[9], patches[10], patches[11], patches[12], patches[13], patches[14]:
            with self.assertRaises(HTTPException) as raised:
                await instances.change_ip("ap-northeast-1", "node-1", credential_id=None,
                                          user=SimpleNamespace(id=1), db=MagicMock())
        self.assertEqual(raised.exception.status_code, 400)
        self.assertIn("未换 IP：A 记录当前指向", raised.exception.detail)
        change.assert_not_called()

    async def test_domain_host_updates_dns_not_panel(self):
        plan = EndpointPlan("v2node", 7, "hk1.example.com", "dns", domain_id=3, record_id="r7", old_ip="198.51.100.8")
        patches = self._patches({"return_value": plan})
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], patches[7], \
                patches[8], patches[9], patches[10], patches[11], patches[12], patches[13], patches[14], \
                patch.object(node_endpoint.dnsmgr, "update_record", return_value={"old_value": "198.51.100.8"}) as update, \
                patch.object(node_endpoint.dnsmgr, "existing_a_records", return_value=[_record("203.0.113.20")]), \
                patch.object(instances.xiaov2board, "sync_node_ip") as sync:
            result = await instances.change_ip("ap-northeast-1", "node-1", credential_id=None,
                                               user=SimpleNamespace(id=1), db=MagicMock())
        self.assertEqual(result.new_ip, "203.0.113.20")
        update.assert_called_once_with(3, "r7", "203.0.113.20")
        sync.assert_not_called()


if __name__ == "__main__":
    unittest.main()
