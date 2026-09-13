import asyncio
import unittest
from time import monotonic
from unittest.mock import patch

from app.services import instance_cache
from app.services.lightsail import LightsailError
from app.routers.instances import _scan_credential_instances


class InstanceCacheTest(unittest.TestCase):
    def setUp(self):
        self.key = (901, 902)
        self.snapshot = instance_cache.store_snapshot(
            self.key,
            {
                "ap-east-1": [
                    {"name": "server-1", "region": "ap-east-1", "state": "running"}
                ]
            },
        )

    def test_freshness_and_invalidation(self):
        self.assertTrue(instance_cache.is_fresh(self.snapshot, 60))
        instance_cache.invalidate(self.key)
        self.assertFalse(instance_cache.is_fresh(self.snapshot, 60))

    def test_upsert_and_remove(self):
        instance_cache.upsert_instance(
            self.key,
            {"name": "server-1", "region": "ap-east-1", "state": "stopped"},
        )
        current = instance_cache.get_snapshot(self.key)
        self.assertIsNotNone(current)
        self.assertEqual(current.all_instances()[0]["state"], "stopped")

        instance_cache.remove_instance(self.key, "ap-east-1", "server-1")
        self.assertEqual(current.all_instances(), [])

    def test_partial_update_and_drop(self):
        instance_cache.update_instance_fields(
            self.key, "ap-east-1", "server-1", state="stopping"
        )
        current = instance_cache.get_snapshot(self.key)
        self.assertEqual(current.all_instances()[0]["state"], "stopping")

        instance_cache.drop(self.key)
        self.assertIsNone(instance_cache.get_snapshot(self.key))


class InstanceScanTest(unittest.IsolatedAsyncioTestCase):
    async def test_regional_failure_keeps_last_known_instances(self):
        key = (903, 904)
        instance_cache.store_snapshot(
            key,
            {
                "ap-east-1": [
                    {"name": "existing", "region": "ap-east-1", "state": "running"}
                ]
            },
        )

        def list_region(_ak, _sk, region):
            if region == "ap-east-1":
                raise LightsailError("temporary error")
            return []

        with (
            patch(
                "app.routers.instances.ls.get_regions",
                return_value=[{"name": "ap-east-1"}, {"name": "us-east-1"}],
            ),
            patch(
                "app.routers.instances.ls.list_instances_in_region",
                side_effect=list_region,
            ),
        ):
            snapshot, errors = await _scan_credential_instances(
                key,
                904,
                "ak",
                "sk",
                asyncio.Semaphore(2),
                60,
                monotonic(),
                True,
            )

        self.assertEqual(snapshot.all_instances()[0]["name"], "existing")
        self.assertEqual(len(errors), 1)


if __name__ == "__main__":
    unittest.main()
