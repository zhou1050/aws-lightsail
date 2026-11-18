import inspect
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError
from fastapi import HTTPException
from pydantic import ValidationError

from app.deps import get_current_admin
from app.routers import organization
from app.schemas import OrganizationAccountCreate
from app.services import organization_accounts as service
from app.services import lightsail as ls


class OrganizationAccountsTest(unittest.TestCase):
    def test_email_rules_follow_aws_create_account_contract(self):
        good = OrganizationAccountCreate(account_name="Project A", email="owner+project@example.com")
        self.assertEqual(good.email, "owner+project@example.com")
        for email in (".owner@example.com", "owner@example", "owner name@example.com", "owner|name@example.com"):
            with self.assertRaises(ValidationError):
                OrganizationAccountCreate(account_name="Project A", email=email)

    def test_name_requires_printable_ascii(self):
        with self.assertRaises(ValidationError):
            OrganizationAccountCreate(account_name="bad\nname", email="owner@example.com")

    def test_member_account_cannot_create_child(self):
        client = MagicMock()
        with patch.object(service, "context", return_value=(client, {"is_management_account": False})):
            with self.assertRaises(ls.LightsailError):
                service.create_account("ak", "sk", "Project A", "owner@example.com")
        client.create_account.assert_not_called()

    def test_management_creation_uses_required_fields_only(self):
        client = MagicMock()
        client.create_account.return_value = {"CreateAccountStatus": {
            "Id": "car-12345678", "AccountName": "Project A", "State": "IN_PROGRESS",
        }}
        with patch.object(service, "context", return_value=(client, {"is_management_account": True})):
            result = service.create_account("ak", "sk", "Project A", "owner@example.com")
        client.create_account.assert_called_once_with(AccountName="Project A", Email="owner@example.com")
        self.assertEqual(result["state"], "IN_PROGRESS")
        self.assertIsNone(result["account_id"])

    def test_empty_intermediate_page_is_followed(self):
        client = MagicMock()
        client.list_accounts.side_effect = [
            {"Accounts": [], "NextToken": "more"},
            {"Accounts": [{"Id": "123456789012", "Name": "A", "State": "ACTIVE"}]},
        ]
        rows = service._pages(client, "list_accounts", "Accounts")
        self.assertEqual(len(rows), 1)
        client.list_accounts.assert_any_call(NextToken="more")

    def test_no_organization_reports_unavailable_without_mutation(self):
        client, sts = MagicMock(), MagicMock()
        sts.get_caller_identity.return_value = {"Account": "123456789012"}
        client.describe_organization.side_effect = ClientError(
            {"Error": {"Code": "AWSOrganizationsNotInUseException"}}, "DescribeOrganization")
        with patch.object(service, "client_for", side_effect=[client, sts]):
            _, result = service.context("ak", "sk")
        self.assertIsNone(result["organization"])
        self.assertFalse(result["is_management_account"])
        client.create_organization.assert_not_called()

    def test_account_and_request_read_failures_are_reported(self):
        client = MagicMock()
        client.list_accounts.return_value = {"Accounts": [{"Id": "123456789012", "Name": "A", "State": "ACTIVE"}]}
        client.list_create_account_status.side_effect = ClientError(
            {"Error": {"Code": "AccessDeniedException"}}, "ListCreateAccountStatus")
        with patch.object(service, "context", return_value=(client, {
            "is_management_account": True, "account_id": "123456789012", "organization": {"id": "o-example"},
        })):
            result = service.overview("ak", "sk")
        self.assertEqual(result["accounts"][0]["state"], "ACTIVE")
        self.assertIn("ListCreateAccountStatus", result["errors"][0])

    def test_creation_endpoint_requires_admin(self):
        self.assertIs(inspect.signature(organization.create_organization_account).parameters["user"].default.dependency, get_current_admin)


class OrganizationRouteTest(unittest.IsolatedAsyncioTestCase):
    async def test_confirmation_required_before_keys_or_aws_access(self):
        body = OrganizationAccountCreate(account_name="Project A", email="owner@example.com")
        with patch.object(organization, "_keys") as keys:
            with self.assertRaises(HTTPException) as caught:
                await organization.create_organization_account(
                    body, credential_id=1, user=SimpleNamespace(id=1), db=MagicMock(),
                )
            keys.assert_not_called()
        self.assertEqual(caught.exception.status_code, 400)
