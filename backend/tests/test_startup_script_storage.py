import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

from app.routers import instances
from app.schemas import InstanceCreate, InstanceSettingsUpdate
from app.services import startup_script as scripts
from app.services.lightsail import LightsailError


def _db():
    db = MagicMock()
    db.get.return_value = None  # no shared default template
    return db


def _setting(**overrides):
    values = {
        "startup_script": None,
        "startup_script_mode": "once",
        "startup_script_applied_hash": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class EncryptedStorageTest(unittest.TestCase):
    def test_script_is_stored_encrypted_and_read_back_verbatim(self):
        setting = _setting()

        scripts.store_script(setting, "  curl -s https://panel/token=SECRET | bash \n")

        self.assertNotIn("SECRET", setting.startup_script)
        self.assertEqual(
            scripts.read_script(setting), "curl -s https://panel/token=SECRET | bash"
        )

    def test_blank_script_clears_storage(self):
        setting = _setting()
        scripts.store_script(setting, "echo hi")
        scripts.store_script(setting, "   \n")

        self.assertIsNone(setting.startup_script)
        self.assertIsNone(scripts.read_script(setting))


class DriftTest(unittest.TestCase):
    def test_saved_edit_is_pending_until_it_is_applied_to_a_new_instance(self):
        setting = _setting()
        self.assertFalse(scripts.is_pending(_db(), setting))

        scripts.store_script(setting, "echo v1")
        self.assertTrue(scripts.is_pending(_db(), setting))

        scripts.mark_applied(_db(), setting)
        self.assertFalse(scripts.is_pending(_db(), setting))

        scripts.store_script(setting, "echo v2")
        self.assertTrue(scripts.is_pending(_db(), setting))

    def test_changing_only_the_mode_is_also_pending(self):
        setting = _setting()
        scripts.store_script(setting, "echo v1")
        scripts.mark_applied(_db(), setting)

        setting.startup_script_mode = "every_boot"

        self.assertTrue(scripts.is_pending(_db(), setting))

    def test_removing_the_script_is_not_pending(self):
        setting = _setting()
        scripts.store_script(setting, "echo v1")
        scripts.mark_applied(_db(), setting)

        scripts.store_script(setting, None)

        self.assertFalse(scripts.is_pending(_db(), setting))


class ValidateTest(unittest.TestCase):
    # Measured with the real builder and a 64-char password: "once" tops out at 14720
    # ASCII characters and "every_boot" at 10565 (base64 inflates it by a third).
    def test_every_boot_limit_is_lower_than_once(self):
        script = "a" * 12000
        scripts.validate(script, "once", platform="LINUX_UNIX")
        with self.assertRaises(LightsailError):
            scripts.validate(script, "every_boot", platform="LINUX_UNIX")

    def test_limit_counts_bytes_not_characters(self):
        # 6000 CJK characters are far below any character cap but 18000 bytes.
        with self.assertRaises(LightsailError):
            scripts.validate("中" * 6000, "once", platform="LINUX_UNIX")
        scripts.validate("中" * 4000, "once", platform="LINUX_UNIX")

    def test_empty_script_needs_no_validation(self):
        scripts.validate(None, "every_boot")
        scripts.validate("  ", "every_boot")


class RouteValidationTest(unittest.IsolatedAsyncioTestCase):
    async def test_create_rejects_oversized_every_boot_script_before_touching_aws(self):
        request = InstanceCreate(
            region="ap-northeast-1",
            instance_name="big-script",
            blueprint_id="ubuntu_24_04",
            bundle_id="nano_3_0",
            credential_id=2,
            startup_script="a" * 12000,
            startup_script_mode="every_boot",
        )
        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", SimpleNamespace(id=2, account_label="t"))),
            patch.object(instances, "_validate_unique_node_binding", return_value=None),
            patch.object(instances.ls, "create_instance") as create_aws,
        ):
            with self.assertRaises(HTTPException) as raised:
                await instances.create_instance(
                    request, user=SimpleNamespace(id=1, is_admin=True), db=_db()
                )

        self.assertEqual(raised.exception.status_code, 422)
        create_aws.assert_not_called()

    async def test_settings_patch_encrypts_the_script_and_flags_it_pending(self):
        setting = _setting(
            monitor_enabled=False,
            monitor_status="disabled",
            monitor_failures=0,
            monitor_message=None,
            xiaov2board_node_id=None,
            xiaov2board_node_type=None,
            monthly_limit_gb=None,
            auto_stop_on_limit=False,
            note=None,
            id=5,
        )
        body = InstanceSettingsUpdate(startup_script="echo TOKEN-123", startup_script_mode="once")
        seen = {}

        def to_out(db, user, raw, credential_id, account_label):
            seen["pending"] = scripts.is_pending(_db(), setting)
            return "out"

        with (
            patch.object(instances, "_external_setting_for_aws_route", return_value=None),
            patch.object(instances, "_keys", return_value=("ak", "sk", SimpleNamespace(id=2, account_label="t"))),
            patch.object(instances, "get_setting", return_value=setting),
            patch.object(instances, "_validate_unique_node_binding", return_value=None),
            patch.object(instances.ls, "get_instance", return_value={}),
            patch.object(instances, "_to_out", side_effect=to_out),
        ):
            out = await instances.update_settings(
                "ap-northeast-1",
                "node",
                body,
                credential_id=2,
                user=SimpleNamespace(id=1, is_admin=True),
                db=_db(),
            )

        self.assertEqual(out, "out")
        self.assertNotIn("TOKEN-123", setting.startup_script)
        self.assertEqual(scripts.read_script(setting), "echo TOKEN-123")
        self.assertTrue(seen["pending"])

    async def test_settings_patch_rejects_oversized_script(self):
        setting = _setting(id=5, xiaov2board_node_id=None, xiaov2board_node_type=None, monitor_enabled=False)
        body = InstanceSettingsUpdate(startup_script="a" * 12000, startup_script_mode="every_boot")
        with (
            patch.object(instances, "_external_setting_for_aws_route", return_value=None),
            patch.object(instances, "_keys", return_value=("ak", "sk", SimpleNamespace(id=2, account_label="t"))),
            patch.object(instances, "get_setting", return_value=setting),
            patch.object(instances, "_validate_unique_node_binding", return_value=None),
        ):
            with self.assertRaises(HTTPException) as raised:
                await instances.update_settings(
                    "ap-northeast-1", "node", body, credential_id=2,
                    user=SimpleNamespace(id=1, is_admin=True), db=_db(),
                )

        self.assertEqual(raised.exception.status_code, 422)
        self.assertIsNone(setting.startup_script)


class BindingKeepsDomainHostTest(unittest.IsolatedAsyncioTestCase):
    async def test_binding_a_domain_node_moves_its_dns_record_not_the_panel_host(self):
        setting = _setting(
            id=5, monitor_enabled=False, monitor_status="disabled", monitor_failures=0,
            monitor_message=None, xiaov2board_node_id=None, xiaov2board_node_type=None,
            monthly_limit_gb=None, auto_stop_on_limit=False, note=None,
        )
        body = InstanceSettingsUpdate(xiaov2board_node_id=9, xiaov2board_node_type="v2node")
        plan = instances.node_endpoint.EndpointPlan(
            "v2node", 9, "hk.example.com", "dns", domain_id=3, record_id="r9"
        )
        with (
            patch.object(instances, "_external_setting_for_aws_route", return_value=None),
            patch.object(instances, "_keys", return_value=("ak", "sk", SimpleNamespace(id=2, account_label="t"))),
            patch.object(instances, "get_setting", return_value=setting),
            patch.object(instances, "_validate_unique_node_binding", return_value=None),
            patch.object(instances.ls, "get_instance", return_value={"public_ip": "203.0.113.9"}),
            patch.object(instances.node_endpoint, "plan_ip_change", return_value=plan),
            patch.object(instances.node_endpoint, "apply_ip_change") as apply_change,
            patch.object(instances.xiaov2board, "sync_node_ip") as sync_host,
            patch.object(instances, "_to_out", return_value="out"),
        ):
            await instances.update_settings(
                "ap-northeast-1", "node", body, credential_id=2,
                user=SimpleNamespace(id=1, is_admin=True), db=_db(),
            )

        apply_change.assert_called_once_with(plan, "203.0.113.9")
        sync_host.assert_not_called()


if __name__ == "__main__":
    unittest.main()
