import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from botocore.exceptions import ClientError, ReadTimeoutError
from fastapi import HTTPException

from app.routers import instances
from app.schemas import InstanceCreate
from app.services import lightsail as ls


class MissingInstanceGuardTests(unittest.TestCase):
    def setUp(self):
        self.patcher = patch.object(ls, "make_client")
        self.client = self.patcher.start().return_value
        self.addCleanup(self.patcher.stop)

    def guard(self):
        return ls.assert_instance_missing("ak", "sk", "ap-northeast-1", "jp21")

    def test_only_explicit_notfound_allows_creation(self):
        for code in ["NotFoundException", "NotFound"]:
            self.client.get_instance.side_effect = ClientError({"Error": {"Code": code}}, "GetInstance")
            self.assertIsNone(self.guard())
        self.client.get_instance.assert_called_with(instanceName="jp21")

    def test_existing_instance_is_preserved(self):
        self.client.get_instance.return_value = {"instance": {"name": "jp21"}}
        with self.assertRaises(ls.LightsailError) as caught:
            self.guard()
        self.assertEqual(caught.exception.code, "InstanceAlreadyExists")
        self.client.create_instances.assert_not_called()
        self.client.put_instance_public_ports.assert_not_called()

    def test_empty_or_different_response_is_unknown(self):
        for response in [{}, {"instance": {"name": "other"}}]:
            self.client.get_instance.return_value = response
            with self.assertRaises(ls.LightsailError) as caught:
                self.guard()
            self.assertEqual(caught.exception.code, "CreateStatusUnknown")

    def test_denied_lookup_does_not_allow_creation(self):
        self.client.get_instance.side_effect = ClientError({"Error": {"Code": "AccessDeniedException"}}, "GetInstance")
        with self.assertRaises(ls.LightsailError) as caught:
            self.guard()
        self.assertEqual(caught.exception.code, "CreateStatusUnknown")
        self.client.create_instances.assert_not_called()

    def test_transport_failure_does_not_allow_creation(self):
        self.client.get_instance.side_effect = ReadTimeoutError(endpoint_url="https://invalid.example")
        with self.assertRaises(ls.LightsailError) as caught:
            self.guard()
        self.assertEqual(caught.exception.code, "CreateStatusUnknown")


class CreateRetryRouteTests(unittest.IsolatedAsyncioTestCase):
    async def check_route(self, guard_error=None, acquire=True):
        body = InstanceCreate(
            region="ap-northeast-1", instance_name="jp21", blueprint_id="debian_12",
            bundle_id="nano_3_1", credential_id=2, password="test-password-123", retry_only_if_missing=True,
        )
        lock = MagicMock()
        lock.acquire.return_value = acquire
        db = MagicMock()
        with patch.object(instances, "_keys", return_value=("ak", "sk", SimpleNamespace(id=2))), \
             patch.object(instances, "_validate_unique_node_binding", return_value=None), \
             patch.object(instances.startup_scripts, "load_default", return_value=None), \
             patch.object(instances.startup_scripts, "effective_for", return_value=None), \
             patch.object(instances.startup_scripts, "validate_effective"), \
             patch.object(instances, "instance_operation_lock", return_value=lock), \
             patch.object(ls, "assert_instance_missing", side_effect=guard_error) as guard, \
             patch.object(instances, "_create_instance_resource", new_callable=AsyncMock) as create, \
             patch.object(instances, "_log"):
            create.side_effect = ls.LightsailError("stop after guard")
            with self.assertRaises(HTTPException) as caught:
                await instances.create_instance(body, user=SimpleNamespace(id=1,is_admin=True), db=db)
            return caught.exception, guard, create, lock

    async def test_existing_returns_structured_conflict_and_never_recreates(self):
        error, guard, create, lock = await self.check_route(ls.LightsailError("exists", code="InstanceAlreadyExists"))
        self.assertEqual(error.status_code, 409)
        self.assertEqual(error.detail["code"], "InstanceAlreadyExists")
        create.assert_not_called()
        guard.assert_called_once_with("ak", "sk", "ap-northeast-1", "jp21")
        lock.release.assert_called_once()

    async def test_unknown_lookup_blocks_create(self):
        error, guard, create, lock = await self.check_route(ls.LightsailError("unknown", code="CreateStatusUnknown"))
        self.assertEqual(error.status_code, 400)
        create.assert_not_called()
        lock.release.assert_called_once()

    async def test_confirmed_missing_proceeds_under_same_operation_lock(self):
        error, guard, create, lock = await self.check_route()
        guard.assert_called_once()
        create.assert_awaited_once()
        self.assertEqual(create.call_args.kwargs["instance_name"], "jp21")
        self.assertEqual(create.call_args.kwargs["root_password"], "test-password-123")
        lock.release.assert_called_once()

    async def test_original_operation_running_blocks_retry_before_lookup(self):
        error, guard, create, lock = await self.check_route(acquire=False)
        self.assertEqual(error.status_code, 409)
        guard.assert_not_called()
        create.assert_not_called()
        lock.release.assert_not_called()
