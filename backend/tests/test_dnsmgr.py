import hashlib
import unittest
from unittest.mock import MagicMock, patch

from app.services import dnsmgr


class DnsmgrClientTest(unittest.TestCase):
    @patch("app.services.dnsmgr.time.time", return_value=1_700_000_000)
    @patch("app.services.dnsmgr.httpx.Client")
    @patch("app.services.dnsmgr.runtime_config")
    def test_signature_uses_apikey_without_uploading_it(
        self, runtime_config, client_cls, _time
    ):
        runtime_config.return_value = dnsmgr.RuntimeConfig(
            True, "https://dns.example.com", 42, "top-secret"
        )
        response = MagicMock(status_code=200)
        response.json.return_value = {"total": 1, "rows": [{"id": 7, "name": "example.com"}]}
        client_cls.return_value.__enter__.return_value.post.return_value = response

        rows = dnsmgr.list_domains()

        self.assertEqual(rows[0]["id"], 7)
        url = client_cls.return_value.__enter__.return_value.post.call_args.args[0]
        payload = client_cls.return_value.__enter__.return_value.post.call_args.kwargs["data"]
        self.assertEqual(url, "https://dns.example.com/api/domain")
        self.assertEqual(payload["uid"], 42)
        self.assertEqual(payload["timestamp"], "1700000000")
        self.assertEqual(
            payload["sign"], hashlib.md5(b"421700000000top-secret").hexdigest()
        )
        self.assertNotIn("apikey", payload)

    @patch("app.services.dnsmgr.httpx.Client")
    @patch("app.services.dnsmgr.runtime_config")
    def test_business_error_message_is_preserved_on_http_200(
        self, runtime_config, client_cls
    ):
        runtime_config.return_value = dnsmgr.RuntimeConfig(True, "https://dns.test", 1, "key")
        response = MagicMock(status_code=200)
        response.json.return_value = {"code": -1, "msg": "该用户未开启API权限"}
        client_cls.return_value.__enter__.return_value.post.return_value = response

        with self.assertRaisesRegex(dnsmgr.DnsmgrError, "该用户未开启API权限"):
            dnsmgr.list_domains()

    @patch("app.services.dnsmgr._post")
    def test_record_list_accepts_dnsmgr_data_envelope(self, post):
        post.return_value = {
            "code": 0,
            "data": [{"RecordId": "r1", "Name": "edge", "Type": "A"}],
        }

        self.assertEqual(dnsmgr.list_records(3)[0]["RecordId"], "r1")

    @patch("app.services.dnsmgr.httpx.Client")
    @patch("app.services.dnsmgr.runtime_config")
    def test_auth_error_message_is_preserved_on_http_403(
        self, runtime_config, client_cls
    ):
        runtime_config.return_value = dnsmgr.RuntimeConfig(True, "https://dns.test", 1, "key")
        response = MagicMock(status_code=403)
        response.json.return_value = {"code": -1, "msg": "时间戳不合法"}
        client_cls.return_value.__enter__.return_value.post.return_value = response

        with self.assertRaisesRegex(dnsmgr.DnsmgrError, "时间戳不合法"):
            dnsmgr.list_domains()

    @patch("app.services.dnsmgr._post", return_value={"code": 0, "msg": "修改成功"})
    @patch("app.services.dnsmgr._record_by_id")
    def test_update_preserves_record_attributes_and_changes_only_value(
        self, record_by_id, post
    ):
        record_by_id.return_value = {
            "RecordId": "record-9",
            "Name": "edge",
            "Type": "A",
            "Value": "198.51.100.8",
            "Line": "default",
            "TTL": 300,
            "MX": 5,
            "Weight": 20,
            "Remark": "origin",
        }

        result = dnsmgr.update_record(3, "record-9", "203.0.113.20")

        path, payload = post.call_args.args
        self.assertEqual(path, "record/update/3")
        self.assertEqual(payload["recordid"], "record-9")
        self.assertEqual(payload["name"], "edge")
        self.assertEqual(payload["type"], "A")
        self.assertEqual(payload["value"], "203.0.113.20")
        self.assertEqual(payload["line"], "default")
        self.assertEqual(payload["ttl"], 300)
        self.assertEqual(payload["mx"], 5)
        self.assertEqual(payload["weight"], 20)
        self.assertEqual(payload["remark"], "origin")
        self.assertEqual(result["old_value"], "198.51.100.8")

    @patch("app.services.dnsmgr._record_by_id")
    @patch("app.services.dnsmgr.list_domains")
    def test_binding_derives_fqdn_and_rejects_non_a_records(
        self, list_domains, record_by_id
    ):
        list_domains.return_value = [{"id": 3, "name": "example.com"}]
        record_by_id.return_value = {"RecordId": "r1", "Name": "edge", "Type": "A"}
        self.assertEqual(dnsmgr.resolve_binding(3, "r1")["host"], "edge.example.com")

        record_by_id.return_value = {"RecordId": "r2", "Name": "edge", "Type": "CNAME"}
        with self.assertRaisesRegex(dnsmgr.DnsmgrError, "只能绑定 A 记录"):
            dnsmgr.resolve_binding(3, "r2")

    @patch("app.services.dnsmgr.list_domains")
    def test_split_fqdn_uses_longest_managed_suffix(self, list_domains):
        list_domains.return_value = [
            {"id": 1, "name": "example.com"},
            {"id": 2, "name": "edge.example.com"},
        ]

        result = dnsmgr.split_fqdn("Node-1.Edge.Example.com.")

        self.assertEqual(result["domain_id"], 2)
        self.assertEqual(result["domain_name"], "edge.example.com")
        self.assertEqual(result["record_name"], "node-1")
        self.assertEqual(result["host"], "node-1.edge.example.com")

    @patch("app.services.dnsmgr.list_domains", return_value=[{"id": 1, "name": "example.com"}])
    def test_split_fqdn_rejects_unmanaged_domain(self, _list_domains):
        with self.assertRaisesRegex(dnsmgr.DnsmgrError, "不属于 dnsmgr 已管理"):
            dnsmgr.split_fqdn("edge.example.net")

    @patch("app.services.dnsmgr._post", return_value={"code": 0, "msg": "新增成功"})
    def test_add_record_uses_add_endpoint(self, post):
        result = dnsmgr.add_record(9, "edge", "203.0.113.9")

        self.assertEqual(post.call_args.args[0], "record/add/9")
        self.assertEqual(
            post.call_args.args[1],
            {
                "name": "edge",
                "type": "A",
                "value": "203.0.113.9",
                "line": "default",
                "ttl": 600,
            },
        )
        self.assertEqual(result["new_value"], "203.0.113.9")

    @patch("app.services.dnsmgr.update_record")
    @patch("app.services.dnsmgr.list_records")
    @patch("app.services.dnsmgr.split_fqdn")
    def test_ensure_record_updates_existing_a_record(self, split, records, update):
        split.return_value = {
            "domain_id": 3,
            "domain_name": "example.com",
            "record_name": "edge",
            "host": "edge.example.com",
        }
        records.return_value = [
            {"RecordId": "r9", "Name": "edge", "Type": "A", "Value": "192.0.2.1"}
        ]
        update.return_value = {"record_id": "r9", "new_value": "203.0.113.9"}

        result = dnsmgr.ensure_record_points_to_ip("edge.example.com", "203.0.113.9")

        update.assert_called_once_with(3, "r9", "203.0.113.9")
        self.assertFalse(result["created"])

    @patch("app.services.dnsmgr.add_record")
    @patch("app.services.dnsmgr.list_records")
    @patch("app.services.dnsmgr.split_fqdn")
    def test_ensure_record_adds_then_discovers_record_id(self, split, records, add):
        split.return_value = {
            "domain_id": 3,
            "domain_name": "example.com",
            "record_name": "new-edge",
            "host": "new-edge.example.com",
        }
        records.side_effect = [
            [],
            [{"RecordId": "new-r", "Name": "new-edge", "Type": "A"}],
        ]

        result = dnsmgr.ensure_record_points_to_ip(
            "new-edge.example.com", "203.0.113.10"
        )

        add.assert_called_once_with(3, "new-edge", "203.0.113.10")
        self.assertTrue(result["created"])
        self.assertEqual(result["record_id"], "new-r")


    @patch("app.services.dnsmgr.update_record")
    @patch("app.services.dnsmgr.add_record")
    @patch("app.services.dnsmgr.list_records")
    @patch("app.services.dnsmgr.split_fqdn")
    def test_existing_a_records_is_read_only_and_matches_only_a_records(
        self, split, records, add, update
    ):
        split.return_value = {
            "domain_id": 3,
            "domain_name": "example.com",
            "record_name": "hk1",
            "host": "hk1.example.com",
        }
        records.return_value = [
            {"RecordId": "r1", "Name": "hk1", "Type": "A", "Value": "198.51.100.7"},
            {"RecordId": "r2", "Name": "hk1.example.com", "Type": "AAAA", "Value": "2001:db8::1"},
            {"RecordId": "r3", "Name": "hk1", "Type": "CNAME", "Value": "other.example.com"},
            {"RecordId": "r4", "Name": "hk2", "Type": "A", "Value": "198.51.100.8"},
        ]

        found = dnsmgr.existing_a_records("hk1.example.com")

        self.assertEqual([record["RecordId"] for record in found], ["r1"])
        self.assertEqual(dnsmgr.record_value_text(found[0]), "198.51.100.7")
        self.assertEqual(dnsmgr.record_value_text({"Value": ["192.0.2.1", "192.0.2.2"]}), "192.0.2.1, 192.0.2.2")
        records.assert_called_once_with(3)
        add.assert_not_called()
        update.assert_not_called()

        split.reset_mock()
        records.return_value = []
        self.assertEqual(dnsmgr.existing_a_records("new.example.com", split.return_value), [])
        split.assert_not_called()

if __name__ == "__main__":
    unittest.main()
