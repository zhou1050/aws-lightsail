import inspect
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, ReadTimeoutError
from botocore.stub import Stubber
from fastapi import HTTPException
from pydantic import ValidationError

from app.deps import get_current_admin
from app.routers import credentials
from app.schemas import QuotaIncreaseRequest
from app.services import quota_requests as service
from app.services.lightsail import LightsailError

QUOTA = {"QuotaCode": "L-4259AF9B", "QuotaName": "Instances", "Value": 64, "Adjustable": True}
REQUEST = {"Id": "request-123", "QuotaCode": "L-4259AF9B", "QuotaName": "Instances",
           "DesiredValue": 128, "Status": "PENDING"}


class QuotaRequestTests(unittest.TestCase):
    def setUp(self):
        self.patcher = patch.object(service, "client_for")
        self.client = self.patcher.start().return_value
        self.addCleanup(self.patcher.stop)
        self.client.get_service_quota.return_value = {"Quota": QUOTA}
        self.client.list_requested_service_quota_change_history_by_quota.return_value = {"RequestedQuotas": []}
        self.client.request_service_quota_increase.return_value = {"RequestedQuota": REQUEST}

    def submit(self, value=128):
        return service.submit("ak", "sk", "ap-northeast-1", "L-4259AF9B", value)

    def test_submit_matches_aws_contract_and_keeps_request_id_without_case(self):
        result = self.submit()
        self.assertEqual(result["request_id"], "request-123")
        self.assertIsNone(result["case_id"])
        self.client.request_service_quota_increase.assert_called_once_with(
            ServiceCode="lightsail", QuotaCode="L-4259AF9B", DesiredValue=128, SupportCaseAllowed=True)

    def test_case_id_kept_distinct_from_request_id(self):
        self.client.request_service_quota_increase.return_value = {
            "RequestedQuota": {**REQUEST, "CaseId": "case-abc", "Status": "CASE_OPENED"}}
        result = self.submit()
        self.assertEqual(result["case_id"], "case-abc")
        self.assertNotEqual(result["request_id"], result["case_id"])

    def test_equal_or_lower_total_not_submitted(self):
        for value in [32, 64]:
            with self.assertRaises(LightsailError):
                self.submit(value)
        self.client.request_service_quota_increase.assert_not_called()

    def test_unadjustable_quota_not_submitted(self):
        self.client.get_service_quota.return_value = {"Quota": {**QUOTA, "Adjustable": False}}
        with self.assertRaises(LightsailError):
            self.submit()
        self.client.request_service_quota_increase.assert_not_called()

    def test_existing_pending_request_on_second_page_reused(self):
        self.client.list_requested_service_quota_change_history_by_quota.side_effect = [
            {"RequestedQuotas": [], "NextToken": "next"},
            {"RequestedQuotas": [{**REQUEST, "DesiredValue": 96}]},
        ]
        result = self.submit()
        self.assertTrue(result["already_pending"])
        self.assertEqual(result["desired_value"], 96)
        self.client.request_service_quota_increase.assert_not_called()
        self.assertEqual(self.client.list_requested_service_quota_change_history_by_quota.call_args.kwargs["NextToken"], "next")

    def test_ambiguous_transport_error_never_repeats_submission(self):
        self.client.request_service_quota_increase.side_effect = ReadTimeoutError(endpoint_url="https://invalid.example")
        with self.assertRaises(LightsailError) as caught:
            self.submit()
        self.assertEqual(caught.exception.code, "QuotaRequestUnknown")
        self.client.request_service_quota_increase.assert_called_once()

    def test_aws_server_error_requires_reconciliation(self):
        self.client.request_service_quota_increase.side_effect = ClientError({
            "Error": {"Code": "ServiceException"}, "ResponseMetadata": {"HTTPStatusCode": 500}}, "RequestServiceQuotaIncrease")
        with self.assertRaises(LightsailError) as caught:
            self.submit()
        self.assertEqual(caught.exception.code, "QuotaRequestUnknown")

    def test_denied_permission_is_explained_without_raw_aws_message(self):
        self.client.get_service_quota.side_effect = ClientError(
            {"Error": {"Code": "AccessDeniedException", "Message": "sensitive AWS payload"}}, "GetServiceQuota")
        with self.assertRaises(LightsailError) as caught:
            self.submit()
        self.assertEqual(caught.exception.code, "AccessDenied")
        self.assertNotIn("sensitive", caught.exception.message)
        self.client.request_service_quota_increase.assert_not_called()

    def test_history_failure_prevents_unsafe_duplicate_submission(self):
        self.client.list_requested_service_quota_change_history_by_quota.side_effect = ReadTimeoutError(endpoint_url="https://invalid.example")
        with self.assertRaises(LightsailError):
            self.submit()
        self.client.request_service_quota_increase.assert_not_called()

    def test_overview_paging_and_partial_failure(self):
        self.client.list_service_quotas.side_effect = ClientError(
            {"Error": {"Code": "AccessDeniedException"}}, "ListServiceQuotas")
        self.client.list_requested_service_quota_change_history.side_effect = [
            {"RequestedQuotas": [REQUEST], "NextToken": "page2"},
            {"RequestedQuotas": [{**REQUEST, "Id": "request-456", "CaseId": "case-two", "Status": "CASE_OPENED"}]},
        ]
        result = service.overview("ak", "sk", "ap-northeast-1")
        self.assertEqual(len(result["requests"]), 2)
        self.assertEqual(result["requests"][1]["case_id"], "case-two")
        self.assertEqual(len(result["errors"]), 1)

    def test_nonfinite_or_nonpositive_values_rejected(self):
        for value in [float("nan"), float("inf"), -1, 0, 10000000001]:
            with self.assertRaises(LightsailError):
                self.submit(value)
        self.client.request_service_quota_increase.assert_not_called()

    def test_schema_rejects_bad_region_code_and_nonfinite(self):
        base = dict(region="ap-northeast-1", quota_code="L-4259AF9B", desired_value=128)
        for changes in [{"region": "https://evil.example"}, {"quota_code": "../bad"}, {"desired_value": float("nan")}]:
            with self.assertRaises(ValidationError):
                QuotaIncreaseRequest(**{**base, **changes})

    def test_missing_confirmation_rejected_before_aws(self):
        body = QuotaIncreaseRequest(region="ap-northeast-1", quota_code="L-4259AF9B", desired_value=128)
        with patch.object(service, "submit") as submit:
            with self.assertRaises(HTTPException) as caught:
                credentials.submit_quota_request(1, body, user=SimpleNamespace(id=1), db=MagicMock())
            self.assertEqual(caught.exception.status_code, 400)
            submit.assert_not_called()

    def test_inaccessible_credential_cannot_submit(self):
        db = MagicMock()
        db.query.return_value.filter_by.return_value.first.return_value = None
        body = QuotaIncreaseRequest(region="ap-northeast-1", quota_code="L-4259AF9B", desired_value=128, confirm_submit=True)
        with patch.object(service, "submit") as submit:
            with self.assertRaises(HTTPException) as caught:
                credentials.submit_quota_request(2, body, user=SimpleNamespace(id=1), db=db)
            self.assertEqual(caught.exception.status_code, 404)
            submit.assert_not_called()

    def test_endpoints_require_admin(self):
        for handler in [credentials.list_quota_requests, credentials.submit_quota_request]:
            self.assertIs(inspect.signature(handler).parameters["user"].default.dependency, get_current_admin)


class AwsQuotaSdkContractTests(unittest.TestCase):
    def test_current_sdk_accepts_documented_submission_and_response(self):
        client = boto3.client("service-quotas", region_name="ap-northeast-1",
                              aws_access_key_id="test", aws_secret_access_key="test",
                              config=Config(retries={"total_max_attempts": 1}))
        with Stubber(client) as stub:
            stub.add_response("get_service_quota", {"Quota": QUOTA}, {"ServiceCode": "lightsail", "QuotaCode": "L-4259AF9B"})
            stub.add_response("list_requested_service_quota_change_history_by_quota", {"RequestedQuotas": []},
                              {"ServiceCode": "lightsail", "QuotaCode": "L-4259AF9B"})
            stub.add_response("request_service_quota_increase", {"RequestedQuota": {**REQUEST, "CaseId": "case-one"}},
                              {"ServiceCode": "lightsail", "QuotaCode": "L-4259AF9B", "DesiredValue": 128, "SupportCaseAllowed": True})
            with patch.object(service, "client_for", return_value=client):
                self.assertEqual(service.submit("ak", "sk", "ap-northeast-1", "L-4259AF9B", 128)["case_id"], "case-one")
            stub.assert_no_pending_responses()


class QuotaCaseCloseTests(unittest.TestCase):
    def setUp(self):
        quota_patch = patch.object(service, "client_for")
        support_patch = patch.object(service, "support_client_for")
        self.quota = quota_patch.start().return_value
        self.support = support_patch.start().return_value
        self.addCleanup(quota_patch.stop)
        self.addCleanup(support_patch.stop)
        self.raw = {**REQUEST, "ServiceCode": "lightsail", "Status": "CASE_OPENED", "CaseId": "12345"}
        self.quota.get_requested_service_quota_change.return_value = {"RequestedQuota": self.raw}
        self.support.describe_cases.return_value = {"cases": [{"caseId": "case-opaque", "displayId": "12345", "status": "pending-amazon"}]}
        self.support.resolve_case.return_value = {"initialCaseStatus": "pending-amazon", "finalCaseStatus": "resolved"}

    def close(self):
        return service.close_case("ak", "sk", "ap-northeast-1", "request-123")

    def test_numeric_display_id_resolved_to_opaque_case_id_without_faking_quota_status(self):
        result = self.close()
        self.quota.get_requested_service_quota_change.assert_called_once_with(RequestId="request-123")
        self.support.describe_cases.assert_called_once_with(displayId="12345", includeResolvedCases=True, includeCommunications=False)
        self.support.resolve_case.assert_called_once_with(caseId="case-opaque")
        self.assertNotIn("status", result)
        self.assertFalse(result["already_closed"])

    def test_opaque_case_id_lookup(self):
        self.raw["CaseId"] = "case-opaque"
        self.close()
        self.assertEqual(self.support.describe_cases.call_args.kwargs["caseIdList"], ["case-opaque"])

    def test_unrelated_service_cannot_close(self):
        self.raw["ServiceCode"] = "ec2"
        with self.assertRaises(LightsailError): self.close()
        self.support.describe_cases.assert_not_called()
        self.support.resolve_case.assert_not_called()

    def test_no_case_and_finished_requests_do_not_close(self):
        for status, case in [("PENDING", None), ("APPROVED", None), ("UNKNOWN", None)]:
            self.raw.update(Status=status, CaseId=case)
            with self.assertRaises(LightsailError): self.close()
        self.support.resolve_case.assert_not_called()

    def test_mismatched_or_ambiguous_support_case_not_closed(self):
        for cases in [[{"caseId": "unrelated", "displayId": "999"}], [],
                      [{"caseId": "a", "displayId": "12345"}, {"caseId": "b", "displayId": "12345"}]]:
            self.support.describe_cases.return_value = {"cases": cases}
            with self.assertRaises(LightsailError): self.close()
        self.support.resolve_case.assert_not_called()

    def test_already_closed_case_does_not_resolve_again(self):
        self.support.describe_cases.return_value["cases"][0]["status"] = "resolved"
        self.assertTrue(self.close()["already_closed"])
        self.support.resolve_case.assert_not_called()

    def test_case_closed_quota_needs_no_support_api(self):
        self.raw["Status"] = "CASE_CLOSED"
        self.assertTrue(self.close()["already_closed"])
        self.support.describe_cases.assert_not_called()

    def test_plan_and_permission_errors_explained_without_raw_payload(self):
        for code, expected in [("SubscriptionRequiredException", "SupportPlanRequired"), ("AccessDeniedException", "AccessDenied")]:
            self.support.describe_cases.side_effect = ClientError({"Error": {"Code": code, "Message": "secret payload"}}, "DescribeCases")
            with self.assertRaises(LightsailError) as caught: self.close()
            self.assertEqual(caught.exception.code, expected)
            self.assertNotIn("secret payload", caught.exception.message)
        self.support.resolve_case.assert_not_called()

    def test_resolve_timeout_does_not_repeat_mutation(self):
        self.support.resolve_case.side_effect = ReadTimeoutError(endpoint_url="https://invalid.example")
        with self.assertRaises(LightsailError): self.close()
        self.support.resolve_case.assert_called_once()

    def test_unconfirmed_or_unowned_route_never_calls_aws(self):
        from app.schemas import QuotaCaseCloseRequest
        with patch.object(service, "close_case") as close:
            with self.assertRaises(HTTPException) as caught:
                credentials.close_quota_case(2, "request-123", QuotaCaseCloseRequest(region="ap-northeast-1"), user=SimpleNamespace(id=1), db=MagicMock())
            self.assertEqual(caught.exception.status_code, 400)
            db = MagicMock()
            db.query.return_value.filter_by.return_value.first.return_value = None
            with self.assertRaises(HTTPException) as caught:
                credentials.close_quota_case(2, "request-123", QuotaCaseCloseRequest(region="ap-northeast-1", confirm_close=True), user=SimpleNamespace(id=1), db=db)
            self.assertEqual(caught.exception.status_code, 404)
            close.assert_not_called()
        self.assertIs(inspect.signature(credentials.close_quota_case).parameters["user"].default.dependency, get_current_admin)

    def test_route_audits_success_without_rewriting_quota(self):
        from app.schemas import QuotaCaseCloseRequest
        db = MagicMock()
        with patch.object(credentials, "_owned_credential", return_value=(None, "ak", "sk")), patch.object(service, "close_case", return_value={"message": "closed"}):
            result = credentials.close_quota_case(2, "request-123", QuotaCaseCloseRequest(region="ap-northeast-1", confirm_close=True), user=SimpleNamespace(id=1), db=db)
        self.assertEqual(result, {"message": "closed"})
        self.assertEqual(db.add.call_args.args[0].action, "close_quota_case")
        db.commit.assert_called_once()

    def test_sdk_contract_for_lookup_and_resolve(self):
        client = boto3.client("support", region_name="us-east-1", aws_access_key_id="test", aws_secret_access_key="test",
                              config=Config(retries={"total_max_attempts": 1}))
        with Stubber(client) as stub:
            stub.add_response("describe_cases", {"cases": [{"caseId": "case-opaque", "displayId": "12345", "status": "pending-amazon"}]},
                              {"displayId": "12345", "includeResolvedCases": True, "includeCommunications": False})
            stub.add_response("resolve_case", {"initialCaseStatus": "pending-amazon", "finalCaseStatus": "resolved"}, {"caseId": "case-opaque"})
            with patch.object(service, "support_client_for", return_value=client): self.close()
            stub.assert_no_pending_responses()


class CloseCaseAfterQuotaFinishedTests(unittest.TestCase):
    setUp = QuotaCaseCloseTests.setUp
    close = QuotaCaseCloseTests.close
    def test_approved_quota_does_not_prevent_closing_open_support_case(self):
        self.raw["Status"] = "APPROVED"
        result = self.close()
        self.assertEqual(result["case_status"], "resolved")
        self.support.resolve_case.assert_called_once_with(caseId="case-opaque")

    def test_unknown_quota_state_uses_actual_support_case_state(self):
        self.raw["Status"] = "UNKNOWN"
        self.support.describe_cases.return_value["cases"][0]["status"] = "resolved"
        result = self.close()
        self.assertTrue(result["already_closed"])
        self.assertEqual(result["case_status"], "resolved")
        self.support.resolve_case.assert_not_called()
