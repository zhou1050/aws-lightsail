import inspect
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError, ReadTimeoutError
from fastapi import HTTPException

from app.deps import get_current_admin
from app.routers import credentials
from app.schemas import AccountPlanUpgradeRequest
from app.services import account_plan
from app.services import lightsail as ls

FREE = {"accountPlanType": "FREE", "accountPlanStatus": "ACTIVE",
        "accountPlanRemainingCredits": {"amount": 70.19, "unit": "USD"}}
PAID = {"accountPlanType": "PAID", "accountPlanStatus": "ACTIVE"}


class AccountPlanTest(unittest.TestCase):
    def setUp(self):
        self.patch = patch.object(account_plan, "client_for")
        self.client = self.patch.start().return_value
        self.addCleanup(self.patch.stop)

    def test_upgrade_sends_only_paid_target_and_returns_confirmed_state(self):
        self.client.get_account_plan_state.return_value = FREE
        self.client.upgrade_account_plan.return_value = PAID
        result = account_plan.upgrade("ak", "sk")
        self.assertEqual(result["plan_type"], "PAID")
        self.client.upgrade_account_plan.assert_called_once_with(accountPlanType="PAID")
        self.assertNotIn("accountId", result)

    def test_already_paid_does_not_send_upgrade(self):
        self.client.get_account_plan_state.return_value = PAID
        self.assertEqual(account_plan.upgrade("ak", "sk")["plan_type"], "PAID")
        self.client.upgrade_account_plan.assert_not_called()

    def test_missing_plan_does_not_send_upgrade(self):
        self.client.get_account_plan_state.side_effect = ClientError(
            {"Error": {"Code": "ResourceNotFoundException"}}, "GetAccountPlanState")
        with self.assertRaises(ls.LightsailError):
            account_plan.upgrade("ak", "sk")
        self.client.upgrade_account_plan.assert_not_called()

    def test_transport_error_reconciles_paid_state_without_repeating_write(self):
        self.client.get_account_plan_state.side_effect = [FREE, PAID]
        self.client.upgrade_account_plan.side_effect = ReadTimeoutError(endpoint_url="https://example.invalid")
        result = account_plan.upgrade("ak", "sk")
        self.assertEqual(result["plan_type"], "PAID")
        self.client.upgrade_account_plan.assert_called_once()

    def test_ambiguous_transport_failure_requires_state_refresh(self):
        self.client.get_account_plan_state.return_value = FREE
        self.client.upgrade_account_plan.side_effect = ReadTimeoutError(endpoint_url="https://example.invalid")
        with self.assertRaises(ls.LightsailError) as caught:
            account_plan.upgrade("ak", "sk")
        self.assertEqual(caught.exception.code, "UpgradeStatusUnknown")
        self.client.upgrade_account_plan.assert_called_once()

    def test_denied_upgrade_is_explained_without_retry(self):
        self.client.get_account_plan_state.return_value = FREE
        self.client.upgrade_account_plan.side_effect = ClientError(
            {"Error": {"Code": "AccessDeniedException"}}, "UpgradeAccountPlan")
        with self.assertRaises(ls.LightsailError) as caught:
            account_plan.upgrade("ak", "sk")
        self.assertEqual(caught.exception.code, "AccessDenied")
        self.assertIn("freetier:UpgradeAccountPlan", caught.exception.message)
        self.client.upgrade_account_plan.assert_called_once()

    def test_false_confirmation_is_rejected_before_aws_request(self):
        with patch.object(account_plan, "upgrade") as upgrade:
            with self.assertRaises(HTTPException) as caught:
                credentials.upgrade_account_plan(
                    1, AccountPlanUpgradeRequest(),
                    user=SimpleNamespace(id=1), db=MagicMock(),
                )
            upgrade.assert_not_called()
        self.assertEqual(caught.exception.status_code, 400)

    def test_upgrade_endpoint_requires_admin(self):
        self.assertIs(inspect.signature(credentials.upgrade_account_plan).parameters["user"].default.dependency, get_current_admin)

    def test_inaccessible_credential_cannot_be_upgraded(self):
        db = MagicMock()
        db.query.return_value.filter_by.return_value.first.return_value = None
        with patch.object(account_plan, "upgrade") as upgrade:
            with self.assertRaises(HTTPException) as caught:
                credentials.upgrade_account_plan(
                    2, AccountPlanUpgradeRequest(confirm_paid=True),
                    user=SimpleNamespace(id=1), db=db,
                )
            upgrade.assert_not_called()
        self.assertEqual(caught.exception.status_code, 404)
