import inspect
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError
from fastapi import HTTPException

from app.deps import get_current_admin
from app.routers import credentials
from app.services import account_regions as regions
from app.services import lightsail as ls


class AccountRegionsTest(unittest.TestCase):
    def setUp(self):
        self.supported = patch.object(ls, "get_regions", return_value=[
            {"name": "ap-east-1", "display_name": "Hong Kong"},
            {"name": "us-east-1", "display_name": "Virginia"},
        ])
        self.supported.start()
        self.addCleanup(self.supported.stop)
        self.client_patch = patch.object(regions, "_client")
        self.client = self.client_patch.start().return_value
        self.addCleanup(self.client_patch.stop)

    def test_lists_pages_and_only_lightsail_supported_regions(self):
        self.client.list_regions.side_effect = [
            {"Regions": [{"RegionName": "ap-east-1", "RegionOptStatus": "DISABLED"}], "NextToken": "two"},
            {"Regions": [{"RegionName": "us-east-1", "RegionOptStatus": "ENABLED_BY_DEFAULT"},
                         {"RegionName": "not-supported", "RegionOptStatus": "DISABLED"}]},
        ]
        rows = regions.list_regions("ak", "sk")
        self.assertEqual([row["status"] for row in rows], ["DISABLED", "ENABLED_BY_DEFAULT"])
        self.client.list_regions.assert_any_call(NextToken="two")

    def test_disabled_region_requests_enable_in_current_account(self):
        self.client.get_region_opt_status.return_value = {"RegionOptStatus": "DISABLED"}
        self.assertEqual(regions.enable_region("ak", "sk", "ap-east-1")["status"], "ENABLING")
        self.client.enable_region.assert_called_once_with(RegionName="ap-east-1")

    def test_enabled_or_enabling_does_not_repeat_request(self):
        for status in ("ENABLED", "ENABLED_BY_DEFAULT", "ENABLING"):
            self.client.get_region_opt_status.return_value = {"RegionOptStatus": status}
            self.assertEqual(regions.enable_region("ak", "sk", "ap-east-1")["status"], status)
        self.client.enable_region.assert_not_called()

    def test_disabling_and_unsupported_regions_rejected(self):
        self.client.get_region_opt_status.return_value = {"RegionOptStatus": "DISABLING"}
        for region in ("ap-east-1", "not-supported"):
            with self.assertRaises(ls.LightsailError):
                regions.enable_region("ak", "sk", region)
        self.client.enable_region.assert_not_called()

    def test_permission_denied_explains_required_permissions(self):
        self.client.list_regions.side_effect = ClientError(
            {"Error": {"Code": "AccessDeniedException"}}, "ListRegions"
        )
        with self.assertRaises(ls.LightsailError) as caught:
            regions.list_regions("ak", "sk")
        self.assertEqual(caught.exception.code, "AccessDenied")
        self.assertIn("account:ListRegions", caught.exception.message)

    def test_other_users_credential_cannot_be_enabled(self):
        db = MagicMock()
        db.query.return_value.filter_by.return_value.first.return_value = None
        with patch.object(regions, "enable_region") as enable:
            with self.assertRaises(HTTPException) as caught:
                credentials.enable_account_region(2, "ap-east-1", user=SimpleNamespace(id=3), db=db)
            enable.assert_not_called()
        self.assertEqual(caught.exception.status_code, 404)
        db.query.return_value.filter_by.assert_called_once_with(id=2, user_id=3)

    def test_enable_endpoint_requires_admin(self):
        self.assertIs(inspect.signature(credentials.enable_account_region).parameters["user"].default.dependency, get_current_admin)
