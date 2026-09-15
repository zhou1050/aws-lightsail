import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import (
    AwsCredential,
    ConsistencyIssue,
    EntryPoint,
    InstanceSetting,
    SniEntry,
    User,
    Xiaov2boardConfig,
)
from app.routers import consistency as consistency_router
from app.schemas import ConsistencyExpectedUpdate
from app.services import consistency


def _panel_node(node_id=7, host="203.0.113.9", port=443, **overrides):
    node = {
        "id": node_id,
        "type": "v2node",
        "name": f"node-{node_id}",
        "host": host,
        "port": port,
        "show": 1,
        "tags": [],
        "tls_settings": {"server_name": "www.example.com"},
    }
    node.update(overrides)
    return node


class ConsistencyTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self.db = self.Session()
        self.user = User(id=1, username="admin", password_hash="hash", is_admin=True)
        self.credential = AwsCredential(
            id=2,
            user_id=1,
            access_key_id_enc="encrypted-ak",
            secret_access_key_enc="encrypted-sk",
            is_default=True,
        )
        self.db.add_all([self.user, self.credential])
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def _aws_setting(self, **overrides):
        values = {
            "user_id": 1,
            "credential_id": 2,
            "region": "ap-northeast-1",
            "instance_name": "jp-node",
            "xiaov2board_node_type": "v2node",
            "xiaov2board_node_id": 7,
        }
        values.update(overrides)
        setting = InstanceSetting(**values)
        self.db.add(setting)
        self.db.commit()
        self.db.refresh(setting)
        return setting

    def _run_aws(self, panel_nodes, public_ip="198.51.100.8"):
        with (
            patch.object(consistency, "get_credential_keys", return_value=("ak", "sk")),
            patch.object(
                consistency.ls,
                "get_instance",
                return_value={"public_ip": public_ip},
            ),
            patch.object(consistency.notifications, "send_notification"),
        ):
            return consistency.run_consistency_check(
                db=self.db,
                panel_nodes=panel_nodes,
                now=datetime(2026, 9, 14, tzinfo=timezone.utc),
            )

    def _set_orphan_exclude_tags(self, value):
        self.db.add(
            Xiaov2boardConfig(
                id=1,
                enabled=True,
                base_url="https://panel.example.com",
                admin_path="admin",
                email="admin@example.com",
                password_enc="encrypted-password",
                verify_ssl=True,
                orphan_exclude_tags=value,
            )
        )
        self.db.commit()

    def test_panel_host_mismatch_is_reported_and_match_is_not(self):
        self._aws_setting()

        mismatch = self._run_aws([_panel_node(host="203.0.113.9")])
        self.assertEqual(mismatch["by_type"], {"panel_host_mismatch": 1})
        issue = self.db.query(ConsistencyIssue).one()
        self.assertEqual(issue.expected_value, "198.51.100.8")
        self.assertEqual(issue.actual_value, "203.0.113.9")

        matched = self._run_aws([_panel_node(host="198.51.100.8")])
        self.assertEqual(matched["total"], 0)
        self.assertEqual(self.db.query(ConsistencyIssue).count(), 0)

    def test_external_node_uses_external_host_without_aws_calls(self):
        setting = InstanceSetting(
            user_id=1,
            credential_id=None,
            region="external-region",
            instance_name="external-node",
            external_host="198.51.100.30",
            xiaov2board_node_type="v2node",
            xiaov2board_node_id=7,
        )
        self.db.add(setting)
        self.db.commit()

        with (
            patch.object(consistency, "get_credential_keys") as keys,
            patch.object(consistency.ls, "get_instance") as get_instance,
            patch.object(consistency.notifications, "send_notification"),
        ):
            result = consistency.run_consistency_check(
                db=self.db, panel_nodes=[_panel_node(host="203.0.113.30")]
            )

        keys.assert_not_called()
        get_instance.assert_not_called()
        self.assertEqual(result["by_type"], {"panel_host_mismatch": 1})
        self.assertEqual(self.db.query(ConsistencyIssue).one().expected_value, "198.51.100.30")

    def test_orphan_panel_node_is_detected_but_template_is_not(self):
        result = consistency.run_consistency_check(
            db=self.db,
            panel_nodes=[
                _panel_node(node_id=8),
                _panel_node(node_id=9, show=0, tags=["template"]),
            ],
        )

        self.assertEqual(result["by_type"], {"orphan_panel_node": 1})
        issue = self.db.query(ConsistencyIssue).one()
        self.assertEqual(issue.node_id, 8)

    def test_orphan_exclude_tags_only_skip_matching_nodes(self):
        self._set_orphan_exclude_tags("relay, ForwardX")

        result = consistency.run_consistency_check(
            db=self.db,
            panel_nodes=[
                _panel_node(node_id=8, tags=["relay"]),
                _panel_node(node_id=9, tags="other,forwardx"),
                _panel_node(node_id=10, tags=["external"]),
            ],
        )

        self.assertEqual(result["by_type"], {"orphan_panel_node": 1})
        self.assertEqual(self.db.query(ConsistencyIssue).one().node_id, 10)

    def test_empty_orphan_exclude_tags_check_every_non_template_node(self):
        self._set_orphan_exclude_tags("")

        result = consistency.run_consistency_check(
            db=self.db,
            panel_nodes=[_panel_node(node_id=8, tags=["relay"])],
        )

        self.assertEqual(result["by_type"], {"orphan_panel_node": 1})

    def test_orphan_exclude_tags_do_not_affect_other_checks(self):
        self._set_orphan_exclude_tags("relay")
        self._aws_setting()

        result = self._run_aws(
            [_panel_node(node_id=7, host="203.0.113.9", tags=["relay"])]
        )

        self.assertEqual(result["by_type"], {"panel_host_mismatch": 1})

    def test_expected_mark_suppresses_repeat_until_actual_value_changes(self):
        self._aws_setting()
        with (
            patch.object(consistency, "get_credential_keys", return_value=("ak", "sk")),
            patch.object(
                consistency.ls,
                "get_instance",
                return_value={"public_ip": "198.51.100.8"},
            ),
            patch.object(consistency.notifications, "send_notification") as notify,
        ):
            consistency.run_consistency_check(
                db=self.db, panel_nodes=[_panel_node(host="203.0.113.9")]
            )
            self.assertEqual(notify.call_count, 1)
            issue = self.db.query(ConsistencyIssue).one()
            consistency_router.mark_consistency_issue_expected(
                issue.id,
                ConsistencyExpectedUpdate(note="Cloudflare 域名为有意配置"),
                user=self.user,
                db=self.db,
            )

            notify.reset_mock()
            consistency.run_consistency_check(
                db=self.db, panel_nodes=[_panel_node(host="203.0.113.9")]
            )
            notify.assert_not_called()
            self.db.refresh(issue)
            self.assertTrue(issue.is_expected)

            consistency.run_consistency_check(
                db=self.db, panel_nodes=[_panel_node(host="203.0.113.10")]
            )
            self.assertEqual(notify.call_count, 1)
            self.db.refresh(issue)
            self.assertFalse(issue.is_expected)
            self.assertIsNone(issue.expected_note)

    def test_port_dns_and_sni_drift_are_reported(self):
        entry = EntryPoint(
            id=5,
            user_id=1,
            name="jp-entry",
            host="jp.example.com",
            service_port=8443,
            management_mode="dns",
            dnsmgr_domain_id=11,
            dnsmgr_record_id="22",
        )
        self.db.add(entry)
        self.db.commit()
        self._aws_setting(active_entry_id=5)
        self.db.add(
            SniEntry(
                user_id=1,
                domain="sni.example.com",
                bound_node_type="v2node",
                bound_node_id=7,
            )
        )
        self.db.commit()
        resolver = MagicMock(return_value={"record_value": "192.0.2.1"})

        with (
            patch.object(consistency, "get_credential_keys", return_value=("ak", "sk")),
            patch.object(
                consistency.ls,
                "get_instance",
                return_value={"public_ip": "198.51.100.8"},
            ),
            patch.object(consistency.notifications, "send_notification"),
        ):
            result = consistency.run_consistency_check(
                db=self.db,
                panel_nodes=[
                    _panel_node(
                        host="198.51.100.8",
                        port=443,
                        protocol="vless",
                        tls=2,
                        tls_settings={"server_name": "other.example.com"},
                    )
                ],
                dns_resolver=resolver,
            )

        self.assertEqual(
            result["by_type"],
            {
                "panel_port_mismatch": 1,
                "dns_target_mismatch": 1,
                "sni_server_name_mismatch": 1,
            },
        )
        resolver.assert_called_once_with(11, "22")

    def test_panel_port_range_matches_entry_port_inside_range(self):
        entry = EntryPoint(
            id=6,
            user_id=1,
            name="hy2-entry",
            host="198.51.100.8",
            service_port=52000,
            management_mode="direct",
        )
        self.db.add(entry)
        self.db.commit()
        self._aws_setting(active_entry_id=6)

        with (
            patch.object(consistency, "get_credential_keys", return_value=("ak", "sk")),
            patch.object(
                consistency.ls,
                "get_instance",
                return_value={"public_ip": "198.51.100.8"},
            ),
            patch.object(consistency.notifications, "send_notification"),
        ):
            result = consistency.run_consistency_check(
                db=self.db,
                panel_nodes=[_panel_node(
                    host="198.51.100.8", port="50000-53000", protocol="hysteria2"
                )],
            )

        self.assertNotIn("panel_port_mismatch", result["by_type"])

    def test_missing_bound_panel_node_is_reported(self):
        self._aws_setting()

        result = self._run_aws([])

        self.assertEqual(result["by_type"], {"panel_node_missing": 1})

    def test_audit_never_mutates_panel_dns_or_local_bindings(self):
        setting = InstanceSetting(
            user_id=1,
            credential_id=None,
            region="external-region",
            instance_name="external-node",
            external_host="198.51.100.30",
            xiaov2board_node_type="v2node",
            xiaov2board_node_id=7,
        )
        self.db.add(setting)
        self.db.commit()
        original_binding = (
            setting.xiaov2board_node_type,
            setting.xiaov2board_node_id,
            setting.external_host,
        )

        with (
            patch.object(consistency.xiaov2board, "update_node") as update_node,
            patch.object(consistency.xiaov2board, "sync_node_ip") as sync_node_ip,
            patch.object(consistency.dnsmgr, "update_record") as update_record,
            patch.object(consistency.dnsmgr, "ensure_record_points_to_ip") as ensure_record,
            patch.object(consistency.notifications, "send_notification"),
        ):
            consistency.run_consistency_check(
                db=self.db, panel_nodes=[_panel_node(host="203.0.113.30")]
            )

        update_node.assert_not_called()
        sync_node_ip.assert_not_called()
        update_record.assert_not_called()
        ensure_record.assert_not_called()
        self.db.refresh(setting)
        self.assertEqual(
            (
                setting.xiaov2board_node_type,
                setting.xiaov2board_node_id,
                setting.external_host,
            ),
            original_binding,
        )


if __name__ == "__main__":
    unittest.main()
