import asyncio
import inspect
import socket
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import asyncssh
from fastapi import HTTPException
from pydantic import ValidationError

from app.deps import get_current_admin
from app.models import OperationLog
from app.routers import instances
from app.schemas import InstanceExecRequest
from app.services import remote_exec

PASSWORD = "correct-horse-battery"


class _Server(asyncssh.SSHServer):
    def password_auth_supported(self):
        return True

    def validate_password(self, username, password):
        return username == "root" and password == PASSWORD


async def _handle(process):
    command = process.command
    if command == "echo hi":
        process.stdout.write("hi\n")
    elif command == "fail":
        process.stderr.write("boom\n")
        process.exit(3)
        return
    elif command == "flood":
        process.stdout.write("x" * (200 * 1024))
        await process.stdout.drain()
    elif command == "sleep":
        await asyncio.sleep(30)
    process.exit(0)


class RemoteExecServiceTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.server = await asyncssh.listen(
            "127.0.0.1",
            0,
            server_factory=_Server,
            server_host_keys=[asyncssh.generate_private_key("ssh-ed25519")],
            process_factory=_handle,
        )
        self.port = self.server.sockets[0].getsockname()[1]

    async def asyncTearDown(self):
        self.server.close()
        await self.server.wait_closed()

    async def _run(self, command, *, password=PASSWORD, timeout=10):
        return await remote_exec.run_command(
            "127.0.0.1", password, command, timeout=timeout, port=self.port
        )

    async def test_captures_stdout_and_exit_status(self):
        result = await self._run("echo hi")
        self.assertEqual(result.stdout, "hi\n")
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.exit_status, 0)
        self.assertFalse(result.timed_out)
        self.assertFalse(result.truncated)

    async def test_nonzero_exit_is_a_result_not_an_error(self):
        result = await self._run("fail")
        self.assertEqual(result.exit_status, 3)
        self.assertEqual(result.stderr, "boom\n")

    async def test_wrong_password_is_reported_as_login_failure(self):
        with self.assertRaises(remote_exec.RemoteExecError) as ctx:
            await self._run("echo hi", password="wrong")
        self.assertIn("登录失败", ctx.exception.message)

    async def test_timeout_kills_and_reports_without_exit_status(self):
        result = await self._run("sleep", timeout=1)
        self.assertTrue(result.timed_out)
        self.assertIsNone(result.exit_status)

    async def test_output_is_capped_but_still_drained(self):
        result = await self._run("flood")
        self.assertTrue(result.truncated)
        self.assertEqual(len(result.stdout), remote_exec.MAX_OUTPUT_BYTES)
        self.assertEqual(result.exit_status, 0)

    async def test_unreachable_host_raises_readable_error(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            free_port = sock.getsockname()[1]
        with self.assertRaises(remote_exec.RemoteExecError) as ctx:
            await remote_exec.run_command(
                "127.0.0.1", PASSWORD, "echo hi", timeout=5, port=free_port
            )
        self.assertIn("无法连接", ctx.exception.message)


class ExecRequestValidationTest(unittest.TestCase):
    def test_rejects_blank_nul_and_out_of_range_timeout(self):
        with self.assertRaises(ValidationError):
            InstanceExecRequest(command="   ")
        with self.assertRaises(ValidationError):
            InstanceExecRequest(command="ls\x00")
        with self.assertRaises(ValidationError):
            InstanceExecRequest(command="ls", timeout_seconds=0)
        with self.assertRaises(ValidationError):
            InstanceExecRequest(command="ls", timeout_seconds=301)
        self.assertEqual(InstanceExecRequest(command="ls").timeout_seconds, 30)


def _user():
    return SimpleNamespace(id=1, is_admin=True)


def _running_instance(**overrides):
    raw = {
        "state": "running",
        "public_ip": "203.0.113.9",
        "blueprint_id": "ubuntu_24_04",
    }
    raw.update(overrides)
    return raw


class ExecEndpointTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        instances._exec_running.clear()
        self.db = MagicMock()
        self.credential = SimpleNamespace(id=2, account_label="test")
        audit = patch.object(instances.command_audit, "SessionLocal")
        audit.start().return_value.__enter__.return_value = self.db
        self.addCleanup(audit.stop)

    async def _call(self, *, command="ls /root", raw=None, setting="default", result=None, run_error=None):
        if setting == "default":
            setting = SimpleNamespace(root_password_enc="token")
        run_result = result or remote_exec.RemoteExecResult(
            exit_status=0, stdout="secret-output\n", stderr="", truncated=False,
            timed_out=False, duration_ms=12,
        )
        async def fake_run(*args, **kwargs):
            if run_error:
                raise run_error
            return run_result
        with (
            patch.object(instances, "_external_setting_for_aws_route", return_value=None),
            patch.object(instances, "get_setting", return_value=setting),
            patch.object(instances, "decrypt_secret", return_value="pw"),
            patch.object(instances, "_keys", return_value=("ak", "sk", self.credential)),
            patch.object(instances.ls, "get_instance", return_value=raw or _running_instance()),
            patch.object(instances.remote_exec, "run_command", side_effect=fake_run) as runner,
        ):
            out = await instances.exec_command(
                "r", "n", InstanceExecRequest(command=command), credential_id=2,
                user=_user(), db=self.db,
            )
        return out, runner

    def _logged(self):
        return [c.args[0] for c in self.db.add.call_args_list if isinstance(c.args[0], OperationLog)]

    def test_route_requires_admin(self):
        default = inspect.signature(instances.exec_command).parameters["user"].default
        self.assertIs(default.dependency, get_current_admin)
        with self.assertRaises(HTTPException) as ctx:
            get_current_admin(SimpleNamespace(is_admin=False))
        self.assertEqual(ctx.exception.status_code, 403)

    async def test_success_returns_output_without_logging_command_or_output(self):
        out, runner = await self._call()
        self.assertEqual(out.stdout, "secret-output\n")
        self.assertEqual(out.exit_status, 0)
        self.assertEqual(runner.call_args.args[:3], ("203.0.113.9", "pw", "ls /root"))
        (log,) = self._logged()
        self.assertEqual(log.action, "exec_command")
        self.assertEqual(log.status, "success")
        self.assertNotIn("ls /root", log.message)
        self.assertIn("不记录正文或输出", log.message)
        self.assertNotIn("secret-output", log.message)

    async def test_nonzero_exit_is_logged_as_error_but_still_returned(self):
        result = remote_exec.RemoteExecResult(2, "", "no such file\n", False, False, 5)
        out, _ = await self._call(result=result)
        self.assertEqual(out.exit_status, 2)
        (log,) = self._logged()
        self.assertEqual(log.status, "error")
        self.assertIn("退出码 2", log.message)

    async def test_connection_failure_is_400_and_logged(self):
        with self.assertRaises(HTTPException) as ctx:
            await self._call(run_error=remote_exec.RemoteExecError("SSH 登录失败"))
        self.assertEqual(ctx.exception.status_code, 400)
        (log,) = self._logged()
        self.assertEqual(log.status, "error")
        self.assertEqual(len(instances._exec_running), 0)

    async def test_preconditions_are_rejected_before_connecting(self):
        cases = [
            ({"setting": None}, 404),
            ({"setting": SimpleNamespace(root_password_enc=None)}, 400),
            ({"raw": _running_instance(blueprint_id="windows_server_2022")}, 400),
            ({"raw": _running_instance(state="stopped")}, 400),
            ({"raw": _running_instance(public_ip=None)}, 400),
        ]
        for kwargs, status in cases:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(HTTPException) as ctx:
                    await self._call(**kwargs)
                self.assertEqual(ctx.exception.status_code, status)
        self.assertEqual(self._logged(), [])

    async def test_second_command_on_same_instance_is_rejected(self):
        instances._exec_running.add((1, 2, "r", "n"))
        with self.assertRaises(HTTPException) as ctx:
            await self._call()
        self.assertEqual(ctx.exception.status_code, 409)

    async def test_external_node_is_rejected(self):
        with patch.object(instances, "_external_setting_for_aws_route", return_value=object()):
            with self.assertRaises(HTTPException) as ctx:
                await instances.exec_command(
                    "r", "n", InstanceExecRequest(command="ls"), credential_id=None,
                    user=_user(), db=self.db,
                )
        self.assertEqual(ctx.exception.status_code, 400)

    async def test_log_write_failure_keeps_completed_result(self):
        from sqlalchemy.exc import OperationalError
        self.db.commit.side_effect = OperationalError("sql", {}, Exception("locked"))
        out, _ = await self._call()
        self.assertEqual(out.exit_status, 0)
        self.assertFalse(out.audit_saved)
        self.db.rollback.assert_called_once()


if __name__ == "__main__":
    unittest.main()
