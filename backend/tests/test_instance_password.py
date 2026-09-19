import string
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

from app.models import OperationLog
from app.routers import instances
from app.schemas import InstanceCreate


def _request(password: str | None = None) -> InstanceCreate:
    return InstanceCreate(
        region="ap-northeast-1",
        instance_name="password-test",
        blueprint_id="ubuntu_24_04",
        bundle_id="nano_3_0",
        credential_id=2,
        password=password,
    )


def _user(user_id: int = 1):
    return SimpleNamespace(
        id=user_id,
        is_admin=False,
        auto_stop_on_limit_default=False,
    )


class InstancePasswordTest(unittest.IsolatedAsyncioTestCase):
    def test_generated_password_is_strong_and_shell_friendly(self):
        dangerous = set("$'\"`\\")
        for _ in range(100):
            password = instances._generate_instance_password()
            self.assertEqual(len(password), 20)
            self.assertTrue(any(char in string.ascii_lowercase for char in password))
            self.assertTrue(any(char in string.ascii_uppercase for char in password))
            self.assertTrue(any(char in string.digits for char in password))
            self.assertTrue(any(char in instances._PASSWORD_SAFE_SYMBOLS for char in password))
            self.assertTrue(dangerous.isdisjoint(password))

    async def test_blank_password_is_generated_encrypted_and_not_logged(self):
        credential = SimpleNamespace(id=2, account_label="test")
        setting = SimpleNamespace()
        db = MagicMock()
        db.get.return_value = None
        lock = MagicMock()
        lock.acquire.return_value = True

        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
            patch.object(
                instances, "_validate_unique_node_binding", return_value=None
            ),
            patch.object(instances, "instance_operation_lock", return_value=lock),
            patch.object(instances, "encrypt_secret", return_value="fernet-token") as encrypt,
            patch.object(
                instances.ls,
                "create_instance",
                return_value={
                    "name": "password-test",
                    "region": "ap-northeast-1",
                    "static_ip_name": "password-test-sip",
                    "message": "实例已创建",
                },
            ) as create_aws,
            patch.object(instances, "get_setting", return_value=setting),
            patch.object(instances.instance_cache, "drop"),
        ):
            result = await instances.create_instance(_request(), user=_user(), db=db)

        generated = create_aws.call_args.args[8]
        self.assertEqual(len(generated), 20)
        encrypt.assert_called_once_with(generated)
        self.assertEqual(setting.root_password_enc, "fernet-token")
        self.assertNotEqual(setting.root_password_enc, generated)
        self.assertNotIn("root_password", result.model_dump())
        logs = [
            call.args[0]
            for call in db.add.call_args_list
            if isinstance(call.args[0], OperationLog)
        ]
        self.assertTrue(logs)
        self.assertTrue(all(generated not in str(log.message or "") for log in logs))

    async def test_view_returns_created_password_without_logging_plaintext(self):
        plaintext = "SafePass9:@Example"
        credential = SimpleNamespace(id=2, account_label="test")
        setting = SimpleNamespace()
        db = MagicMock()
        db.get.return_value = None
        lock = MagicMock()
        lock.acquire.return_value = True

        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
            patch.object(
                instances, "_validate_unique_node_binding", return_value=None
            ),
            patch.object(instances, "instance_operation_lock", return_value=lock),
            patch.object(instances, "encrypt_secret", return_value="fernet-token"),
            patch.object(
                instances.ls,
                "create_instance",
                return_value={
                    "name": "password-test",
                    "region": "ap-northeast-1",
                    "static_ip_name": "password-test-sip",
                    "message": "实例已创建",
                },
            ) as create_aws,
            patch.object(instances, "get_setting", return_value=setting),
            patch.object(instances.instance_cache, "drop"),
        ):
            await instances.create_instance(
                _request(password=plaintext), user=_user(), db=db
            )

        self.assertEqual(create_aws.call_args.args[8], plaintext)
        db.reset_mock()
        with (
            patch.object(instances, "get_setting", return_value=setting),
            patch.object(instances, "decrypt_secret", return_value=plaintext) as decrypt,
        ):
            response = instances.get_instance_credentials(
                "ap-northeast-1",
                "password-test",
                credential_id=2,
                user=_user(),
                db=db,
            )

        self.assertEqual(response.root_password, plaintext)
        decrypt.assert_called_once_with("fernet-token")
        logs = [
            call.args[0]
            for call in db.add.call_args_list
            if isinstance(call.args[0], OperationLog)
        ]
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0].action, "view_instance_password")
        self.assertNotIn(plaintext, str(logs[0].message or ""))

    def test_other_user_cannot_view_password(self):
        db = MagicMock()
        db.get.return_value = None
        with (
            patch.object(instances, "get_setting", return_value=None),
            patch.object(instances, "decrypt_secret") as decrypt,
        ):
            with self.assertRaises(HTTPException) as raised:
                instances.get_instance_credentials(
                    "ap-northeast-1",
                    "password-test",
                    credential_id=2,
                    user=_user(user_id=99),
                    db=db,
                )

        self.assertEqual(raised.exception.status_code, 404)
        decrypt.assert_not_called()


if __name__ == "__main__":
    unittest.main()
