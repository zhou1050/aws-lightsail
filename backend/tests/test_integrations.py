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


if __name__ == "__main__":
    unittest.main()
