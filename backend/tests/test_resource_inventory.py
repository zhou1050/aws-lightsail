import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError
from fastapi import HTTPException

from app.routers import resources
from app.services import resource_inventory as inventory
from app.services import lightsail as ls
from app.services.traffic import NoCredentialsError


class ResourceInventoryTest(unittest.TestCase):
    def test_enabled_region_discovery_paginates_and_excludes_disabled(self):
        client = MagicMock()
        client.list_regions.side_effect = [
            {"Regions": [{"RegionName": "us-east-1", "RegionOptStatus": "ENABLED_BY_DEFAULT"}], "NextToken": "two"},
            {"Regions": [{"RegionName": "ap-east-1", "RegionOptStatus": "DISABLED"},
                         {"RegionName": "ap-southeast-1", "RegionOptStatus": "ENABLED"}]},
        ]
        with patch.object(inventory, "client_for", return_value=client):
            self.assertEqual(inventory.enabled_regions("ak", "sk"), ["ap-southeast-1", "us-east-1"])
        client.list_regions.assert_any_call(NextToken="two")

    def test_ec2_region_discovery_fallback(self):
        account, ec2 = MagicMock(), MagicMock()
        account.list_regions.side_effect = RuntimeError("denied")
        ec2.describe_regions.return_value = {"Regions": [
            {"RegionName": "r1", "OptInStatus": "opt-in-not-required"},
            {"RegionName": "r2", "OptInStatus": "not-opted-in"},
        ]}
        with patch.object(inventory, "client_for", side_effect=[account, ec2]):
            self.assertEqual(inventory.enabled_regions("ak", "sk"), ["r1"])

    def test_ec2_reservations_pages_and_name_tags(self):
        client = MagicMock()
        client.describe_instances.side_effect = [
            {"Reservations": [{"Instances": [{"InstanceId": "i-1", "Tags": [{"Key": "Name", "Value": "manual"}],
                                            "State": {"Name": "running"}, "PublicIpAddress": "192.0.2.1"}]}], "NextToken": "more"},
            {"Reservations": [{"Instances": [{"InstanceId": "i-2"}]}]},
        ]
        with patch.object(inventory, "client_for", return_value=client):
            rows, error = inventory.collect_type(inventory.TYPES[0], "ak", "sk", "r1")
        self.assertIsNone(error)
        self.assertEqual([row["resource_id"] for row in rows], ["i-1", "i-2"])
        self.assertEqual(rows[0]["name"], "manual")
        self.assertEqual(rows[0]["state"], "running")
        self.assertEqual(rows[0]["public_ip"], "192.0.2.1")
        client.describe_instances.assert_any_call(NextToken="more")

    def test_snapshot_query_is_limited_to_current_account(self):
        spec = next(spec for spec in inventory.TYPES if spec.operation == "describe_snapshots")
        client = MagicMock()
        client.describe_snapshots.return_value = {"Snapshots": []}
        with patch.object(inventory, "client_for", return_value=client):
            inventory.collect_type(spec, "ak", "sk", "r1")
        client.describe_snapshots.assert_called_once_with(OwnerIds=["self"])

    def test_later_page_permission_failure_preserves_earlier_resources(self):
        client = MagicMock()
        client.describe_instances.side_effect = [
            {"Reservations": [{"Instances": [{"InstanceId": "i-1"}]}], "NextToken": "more"},
            ClientError({"Error": {"Code": "UnauthorizedOperation"}}, "DescribeInstances"),
        ]
        with patch.object(inventory, "client_for", return_value=client):
            rows, error = inventory.collect_type(inventory.TYPES[0], "ak", "sk", "r1")
        self.assertEqual(rows[0]["resource_id"], "i-1")
        self.assertEqual(error["code"], "UnauthorizedOperation")
        self.assertEqual(error["operation"], "describe_instances")

    def test_bucket_pages_use_returned_region_and_selected_region_filter(self):
        client = MagicMock()
        client.list_buckets.side_effect = [
            {"Buckets": [{"Name": "first", "BucketRegion": "r1"}], "ContinuationToken": "more"},
            {"Buckets": [{"Name": "second", "BucketRegion": "r2"}]},
        ]
        with patch.object(inventory, "client_for", return_value=client):
            rows, error = inventory.collect_buckets("ak", "sk", "r2")
        self.assertIsNone(error)
        self.assertEqual([row["name"] for row in rows], ["second"])
        client.list_buckets.assert_any_call(MaxBuckets=1000, ContinuationToken="more")

    def test_disabled_region_is_rejected_before_resource_reads(self):
        with patch.object(inventory, "enabled_regions", return_value=["r1"]), patch.object(inventory, "collect_type") as collect:
            with self.assertRaises(ls.LightsailError):
                inventory.scan("ak", "sk", "disabled")
            collect.assert_not_called()

    def test_scan_reports_permission_failure_separately_from_zero_resources(self):
        spec = inventory.TYPES[0]
        error = {"service": "ec2", "operation": "describe_instances", "region": "r1", "code": "AccessDenied", "message": "denied"}
        with (
            patch.object(inventory, "enabled_regions", return_value=["r1"]),
            patch.object(inventory.ls, "get_regions", return_value=[{"name": "r1"}]),
            patch.object(inventory, "TYPES", [spec]),
            patch.object(inventory, "collect_type", return_value=([], error)),
            patch.object(inventory, "collect_buckets", return_value=([], None)),
        ):
            result = inventory.scan("ak", "sk")
        self.assertEqual(result["items"], [])
        self.assertEqual(result["errors"], [error])
        self.assertEqual(result["successful_queries"], 1)
        self.assertEqual(result["total_queries"], 2)

    def test_client_initialization_failure_is_local_to_collector(self):
        with patch.object(inventory, "client_for", side_effect=RuntimeError("no endpoint")):
            rows, error = inventory.collect_type(inventory.TYPES[0], "ak", "sk", "r1")
        self.assertEqual(rows, [])
        self.assertIsNotNone(error)

    def test_route_rejects_inaccessible_credential(self):
        with patch.object(resources, "get_user_aws_keys_and_cred", side_effect=NoCredentialsError("denied")):
            with self.assertRaises(HTTPException):
                resources._keys(SimpleNamespace(id=1), 2)
