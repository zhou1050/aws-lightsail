import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.routers import integrations
from app.schemas import DnsmgrConfigUpdate, V2NodeBatchDelete, Xiaov2boardConfigUpdate


class V2NodeBatchDeleteTest(unittest.TestCase):
    @patch("app.routers.integrations.xiaov2board.delete_node")
    def test_batch_delete_reports_each_success_and_failure(self, delete_node):
        delete_node.side_effect = [
            {"deleted": True},
            RuntimeError("panel rejected node"),
            {"deleted": True},
        ]
        db = MagicMock()

        result = integrations.batch_delete_xiaov2board_v2nodes(
            V2NodeBatchDelete(ids=[11, 12, 13]),
            user=SimpleNamespace(id=1),
            db=db,
        )

        self.assertEqual(result["succeeded"], [11, 13])
        self.assertEqual(result["failed"], [{"id": 12, "error": "panel rejected node"}])
        self.assertEqual(delete_node.call_count, 3)
        db.commit.assert_called_once()


class Xiaov2boardConfigTest(unittest.TestCase):
    @patch("app.routers.integrations._public_config", return_value={"saved": True})
    @patch("app.routers.integrations.encrypt_secret")
    def test_server_token_is_encrypted_and_saved_separately(
        self, encrypt_secret, _public_config
    ):
        encrypt_secret.side_effect = lambda value: f"encrypted:{value}"
        row = SimpleNamespace(
            enabled=True,
            base_url="https://old.example.com",
            admin_path="admin",
            email="old@example.com",
            password_enc="encrypted:old-password",
            server_token_enc=None,
            verify_ssl=True,
            updated_at=None,
        )
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = row
        body = Xiaov2boardConfigUpdate(
            base_url="https://panel.example.com",
            admin_path="admin",
            email="admin@example.com",
            server_token="agent-server-token",
        )

        integrations.save_xiaov2board_config(
            body, user=SimpleNamespace(id=1), db=db
        )

        self.assertEqual(row.password_enc, "encrypted:old-password")
        self.assertEqual(row.server_token_enc, "encrypted:agent-server-token")
        self.assertNotEqual(row.password_enc, row.server_token_enc)
        db.commit.assert_called_once()


class DnsmgrConfigTest(unittest.TestCase):
    @patch("app.routers.integrations._public_dnsmgr_config", return_value={"saved": True})
    @patch("app.routers.integrations.encrypt_secret")
    def test_apikey_is_encrypted_and_existing_secret_can_be_preserved(
        self, encrypt_secret, _public_config
    ):
        encrypt_secret.side_effect = lambda value: f"encrypted:{value}"
        row = SimpleNamespace(
            enabled=False,
            base_url="https://old.example.com",
            uid=1,
            apikey_enc="encrypted:old-key",
            updated_at=None,
        )
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = row

        integrations.save_dnsmgr_config(
            DnsmgrConfigUpdate(
                enabled=True,
                base_url="https://dns.example.com",
                uid=42,
                apikey="new-key",
            ),
            user=SimpleNamespace(id=1),
            db=db,
        )

        self.assertEqual(row.apikey_enc, "encrypted:new-key")
        self.assertEqual(row.uid, 42)
        db.commit.assert_called_once()

    @patch("app.routers.integrations.dnsmgr.list_domains", return_value=[{"id": 1}])
    def test_connection_test_uses_domain_list(self, list_domains):
        result = integrations.test_dnsmgr_config(SimpleNamespace(id=1))

        self.assertTrue(result["success"])
        self.assertIn("1 个域名", result["message"])
        list_domains.assert_called_once_with()


class DnsRecordPointTest(unittest.TestCase):
    _binding = {"domain_id": 3, "domain_name": "example.com", "record_name": "hk1", "host": "hk1.example.com"}

    def _call(self, records, **body):
        from app.schemas import DnsRecordPoint

        db = MagicMock()
        payload = {"fqdn": "HK1.example.com", "ip": "203.0.113.20", **body}
        with (
            patch.object(integrations.dnsmgr, "split_fqdn", return_value=self._binding),
            patch.object(integrations.dnsmgr, "existing_a_records", return_value=records),
            patch.object(integrations.dnsmgr, "ensure_record_points_to_ip", return_value={"record_id": "r7"}) as ensure,
        ):
            try:
                result = integrations.point_dnsmgr_record(DnsRecordPoint(**payload), user=SimpleNamespace(id=1), db=db)
            except integrations.HTTPException as exc:
                return exc, ensure, db
        return result, ensure, db

    def test_existing_record_elsewhere_requires_confirmation(self):
        records = [{"RecordId": "r7", "Name": "hk1", "Type": "A", "Value": "198.51.100.8"}]
        raised, ensure, db = self._call(records)
        self.assertEqual(raised.status_code, 409)
        self.assertIn("已有 A 记录指向 198.51.100.8", raised.detail)
        ensure.assert_not_called()

        result, ensure, db = self._call(records, confirm_overwrite=True)
        self.assertTrue(result["changed"])
        ensure.assert_called_once_with("hk1.example.com", "203.0.113.20")
        db.commit.assert_called_once()

    def test_new_or_already_matching_record(self):
        result, ensure, _db = self._call([])
        self.assertTrue(result["changed"])
        ensure.assert_called_once()

        same = [{"RecordId": "r7", "Name": "hk1", "Type": "A", "Value": "203.0.113.20"}]
        result, ensure, _db = self._call(same)
        self.assertFalse(result["changed"])
        ensure.assert_not_called()

    def test_invalid_ip_and_unmanaged_domain_are_rejected(self):
        raised, ensure, _db = self._call([], ip="not-an-ip")
        self.assertEqual(raised.status_code, 400)
        ensure.assert_not_called()

        from app.schemas import DnsRecordPoint

        with patch.object(integrations.dnsmgr, "split_fqdn", side_effect=integrations.dnsmgr.DnsmgrError("不属于 dnsmgr 已管理的任何域名")):
            with self.assertRaises(integrations.HTTPException) as unmanaged:
                integrations.point_dnsmgr_record(
                    DnsRecordPoint(fqdn="hk1.other.com", ip="203.0.113.20"), user=SimpleNamespace(id=1), db=MagicMock()
                )
        self.assertEqual(unmanaged.exception.status_code, 400)


class BoundInstanceIpTest(unittest.TestCase):
    def _db(self, setting, credential=None):
        db = MagicMock()
        db.query.return_value.filter.return_value.first.side_effect = [setting, credential]
        return db

    def test_unbound_external_and_aws_instances(self):
        self.assertEqual(
            integrations.v2node_bound_instance_ip(7, user=SimpleNamespace(id=1), db=self._db(None)),
            {"bound": False, "public_ip": None},
        )
        external = SimpleNamespace(region="hk", instance_name="ext", credential_id=None, external_host="198.51.100.30")
        result = integrations.v2node_bound_instance_ip(7, user=SimpleNamespace(id=1), db=self._db(external))
        self.assertEqual((result["public_ip"], result["source"]), ("198.51.100.30", "external"))

        aws = SimpleNamespace(region="ap-northeast-1", instance_name="jp", credential_id=2, external_host=None)
        with (
            patch.object(integrations, "get_credential_keys", return_value=("ak", "sk")),
            patch.object(integrations.ls, "get_instance", return_value={"public_ip": "52.68.167.130"}) as get_instance,
        ):
            result = integrations.v2node_bound_instance_ip(7, user=SimpleNamespace(id=1), db=self._db(aws, SimpleNamespace(id=2)))
        get_instance.assert_called_once_with("ak", "sk", "ap-northeast-1", "jp")
        self.assertEqual((result["public_ip"], result["source"], result["name"]), ("52.68.167.130", "aws", "jp"))


if __name__ == "__main__":
    unittest.main()
