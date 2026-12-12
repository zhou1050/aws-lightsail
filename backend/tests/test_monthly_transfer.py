import unittest
from unittest.mock import MagicMock, patch
from app.services import lightsail as ls
from app.schemas import InstanceOut

class MonthlyTransferTests(unittest.TestCase):
    def normalized(self, networking):
        raw = {"name":"server", "networking":networking,"state":{"name":"running"},"hardware":{"ramSizeInGb":2}}
        client = MagicMock();client.get_instance.return_value={"instance":raw}
        with patch.object(ls,"make_client",return_value=client), patch.object(ls,"_paginate_instances",return_value=[raw]), patch.object(ls,"_paginate_static_ips",return_value=[]):
            return ls.list_instances_in_region("ak","sk","ap-southeast-1")[0],ls.get_instance("ak","sk","ap-southeast-1","server")

    def test_uses_per_instance_aws_allocation_for_list_and_detail(self):
        for raw in self.normalized({"monthlyTransfer":{"gbPerMonthAllocated":1536}}):
            self.assertEqual(raw["monthly_transfer_gb"],1536)
            self.assertEqual(InstanceOut(**raw).monthly_transfer_gb,1536)

    def test_missing_allocation_is_unknown_not_guessed_from_ram(self):
        for networking in [None,{}, {"monthlyTransfer":None}]:
            for raw in self.normalized(networking): self.assertIsNone(raw["monthly_transfer_gb"])

    def test_zero_allocation_is_not_replaced_by_default(self):
        for raw in self.normalized({"monthlyTransfer":{"gbPerMonthAllocated":0}}):
            self.assertEqual(raw["monthly_transfer_gb"],0)
