import unittest
from unittest.mock import MagicMock, patch
from botocore.exceptions import ClientError
from app.services import lightsail as ls

NETWORK = ClientError({"Error": {
    "Code": "InvalidInputException",
    "Message": "We are having trouble with your network settings. Please try again later.",
}}, "CreateInstances")
MISSING = ClientError({"Error": {"Code": "NotFoundException"}}, "GetInstance")


class CreateNetworkRetryTest(unittest.TestCase):
    def setUp(self):
        self.client = MagicMock()
        self.kwargs = {"instanceNames": ["hk02"], "availabilityZone": "ap-east-1a",
                       "blueprintId": "debian_12", "bundleId": "nano_3_1", "userData": "private-script"}

    @patch.object(ls.time, "sleep")
    def test_confirmed_missing_retries_same_payload_then_recovers(self, sleep):
        self.client.create_instances.side_effect = [NETWORK, {}]
        self.client.get_instance.side_effect = MISSING
        self.assertEqual(ls._create_instances_with_network_retry(self.client, self.kwargs), 1)
        self.assertEqual(self.client.create_instances.call_count, 2)
        for call in self.client.create_instances.call_args_list:
            self.assertEqual(call.kwargs, self.kwargs)
        sleep.assert_called_once_with(5)

    @patch.object(ls.time, "sleep")
    def test_existing_instance_stops_retry_and_does_not_open_ports(self, sleep):
        self.client.create_instances.side_effect = NETWORK
        self.client.get_instance.return_value = {"instance": {"name": "hk02"}}
        with self.assertRaises(ls.LightsailError) as caught:
            ls._create_instances_with_network_retry(self.client, self.kwargs)
        self.assertEqual(caught.exception.code, "CreateNeedsReconciliation")
        self.client.create_instances.assert_called_once()
        self.client.put_instance_public_ports.assert_not_called()

    @patch.object(ls.time, "sleep")
    def test_uncertain_lookup_does_not_resend_create(self, sleep):
        self.client.create_instances.side_effect = NETWORK
        self.client.get_instance.side_effect = TimeoutError("lookup timed out")
        with self.assertRaises(ls.LightsailError) as caught:
            ls._create_instances_with_network_retry(self.client, self.kwargs)
        self.assertEqual(caught.exception.code, "CreateStatusUnknown")
        self.client.create_instances.assert_called_once()

    @patch.object(ls.time, "sleep")
    def test_permission_or_quota_errors_are_not_retried(self, sleep):
        error = ClientError({"Error": {"Code": "InvalidInputException", "Message": "quota exceeded"}}, "CreateInstances")
        self.client.create_instances.side_effect = error
        with self.assertRaises(ClientError):
            ls._create_instances_with_network_retry(self.client, self.kwargs)
        self.client.create_instances.assert_called_once()
        self.client.get_instance.assert_not_called()
        sleep.assert_not_called()

    @patch.object(ls.time, "sleep")
    def test_retry_limit_is_three_attempts(self, sleep):
        self.client.create_instances.side_effect = NETWORK
        self.client.get_instance.side_effect = MISSING
        with self.assertRaises(ls.LightsailError) as caught:
            ls._create_instances_with_network_retry(self.client, self.kwargs)
        self.assertEqual(caught.exception.code, "CreateNetworkInitializationFailed")
        self.assertEqual(self.client.create_instances.call_count, 3)
        self.assertEqual(self.client.get_instance.call_count, 3)

    @patch.object(ls.time, "sleep")
    def test_successful_but_empty_lookup_is_unknown(self, sleep):
        self.client.create_instances.side_effect = NETWORK
        self.client.get_instance.return_value = {}
        with self.assertRaises(ls.LightsailError) as caught:
            ls._create_instances_with_network_retry(self.client, self.kwargs)
        self.assertEqual(caught.exception.code, "CreateStatusUnknown")
        self.client.create_instances.assert_called_once()
