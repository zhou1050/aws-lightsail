import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError
from fastapi import HTTPException, Response

from app.routers.credentials import query_billing
from app.services import billing

NOW = datetime(2026, 11, 16, tzinfo=timezone.utc)
ACCOUNT = "123456789012"


def credit(amount, estimate=None, **overrides):
    row = {
        "creditType": "Promotion",
        "creditStatus": "ENABLED",
        "remainingAmount": {"currencyCode": "USD", "currencyAmount": amount},
        "endDate": NOW + timedelta(days=20),
    }
    if estimate is not None:
        row["estimatedAmount"] = {"currencyCode": "USD", "currencyAmount": estimate}
    return {**row, **overrides}


def period(month, records):
    return {
        "TimePeriod": {"Start": f"2026-{month}-01"},
        "Estimated": month == "11",
        "Groups": [
            {"Keys": [kind], "Metrics": {"UnblendedCost": {"Amount": amount, "Unit": "USD"}}}
            for kind, amount in records
        ],
    }


class BillingTest(unittest.TestCase):
    def test_active_promotions_only_and_estimated_balance(self):
        client = Mock()
        future = NOW + timedelta(days=5)
        client.get_credits.return_value = {"credits": [
            credit("-25.50", "-10.50", endDate=future),
            credit("-5", "-4"),
            credit("-70", "-60", creditStatus="DISABLED"),
            credit("-90", "-50", endDate=NOW),
            credit("-40", "-40", creditType="Refund"),
        ]}
        self.assertEqual(billing._balances(client, ACCOUNT, NOW), [{
            "currency": "USD", "remaining": Decimal("30.50"),
            "estimated": Decimal("14.50"), "nearest_expiry": future,
        }])
        client.get_credits.assert_called_once_with(accountId=ACCOUNT, startDate=NOW-timedelta(days=364))

    def test_missing_credit_estimate_does_not_look_like_zero(self):
        client = Mock()
        client.get_credits.return_value = {"credits": [credit("-12"), credit("-9", "-5")]}
        self.assertIsNone(billing._balances(client, ACCOUNT, NOW)[0]["estimated"])

    def test_monthly_spend_scoped_to_account_and_combines_pages(self):
        client = Mock()
        client.get_cost_and_usage.side_effect = [
            {"ResultsByTime": [period("10", [("Usage", "25")]), period("11", [("Usage", "10")])],
             "NextPageToken": "second"},
            {"ResultsByTime": [period("10", [("Credit", "-20")]), period("11", [("Refund", "-2")])]},
        ]
        last, current = billing._monthly_costs(client, ACCOUNT, NOW)
        self.assertEqual((last["before_credits"], last["net"], last["estimated"]), (25, 5, False))
        self.assertEqual((current["before_credits"], current["net"], current["estimated"]), (10, 8, True))
        first, second = [call.kwargs for call in client.get_cost_and_usage.call_args_list]
        self.assertEqual(first["TimePeriod"], {"Start": "2026-10-01", "End": "2026-11-16"})
        self.assertEqual(first["Filter"]["Dimensions"], {"Key": "LINKED_ACCOUNT", "Values": [ACCOUNT]})
        self.assertEqual(second["NextPageToken"], "second")

    def test_credit_permission_failure_preserves_cost_results(self):
        with patch.object(billing.boto3, "Session") as make_session:
            sts, credits, costs, free_tier = Mock(), Mock(), Mock(), Mock()
            make_session.return_value.client.side_effect = [sts, credits, costs, free_tier]
            sts.get_caller_identity.return_value = {"Account": ACCOUNT}
            credits.get_credits.side_effect = ClientError(
                {"Error": {"Code": "AccessDeniedException"}}, "GetCredits"
            )
            costs.get_cost_and_usage.return_value = {"ResultsByTime": []}
            free_tier.get_account_plan_state.side_effect = ClientError(
                {"Error": {"Code": "ResourceNotFoundException"}}, "GetAccountPlanState"
            )
            result = billing.query_account("ak", "sk")
        self.assertIsNone(result["balances"])
        self.assertIn("billing:GetCredits", result["credit_error"])
        self.assertEqual(result["costs"], [])

    def test_free_tier_plan_retains_separate_credit_balance(self):
        client = Mock()
        client.get_account_plan_state.return_value = {
            "accountPlanType": "FREE", "accountPlanStatus": "ACTIVE",
            "accountPlanRemainingCredits": {"amount": 70.19, "unit": "USD"},
        }
        result = billing._free_tier_plan(client)
        self.assertEqual(result["remaining"], Decimal("70.19"))
        self.assertEqual(result["currency"], "USD")

    def test_free_tier_missing_plan_is_unavailable_instead_of_zero(self):
        client = Mock()
        client.get_account_plan_state.side_effect = ClientError(
            {"Error": {"Code": "ResourceNotFoundException"}}, "GetAccountPlanState"
        )
        self.assertIsNone(billing._free_tier_plan(client))

    def test_other_users_credential_cannot_be_queried(self):
        db = Mock()
        db.query.return_value.filter_by.return_value.first.return_value = None
        with patch.object(billing, "query_account") as query:
            with self.assertRaises(HTTPException) as caught:
                query_billing(2, Response(), user=SimpleNamespace(id=11), db=db)
            query.assert_not_called()
        self.assertEqual(caught.exception.status_code, 404)
        db.query.return_value.filter_by.assert_called_once_with(id=2, user_id=11)
