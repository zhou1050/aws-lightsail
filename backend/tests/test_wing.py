import unittest
from app.routers.wing import allowed, records

class GatewayTest(unittest.TestCase):
    def test_routes(self):
        for path in ("auth/login","auth/password","../auth/me","cloud/../me","cloud/%2e","//cloud/state","nk/other"):
            self.assertFalse(allowed(path, "POST"))
        self.assertTrue(allowed("cloud/state", "GET"))
        self.assertTrue(allowed("cloud/accounts/a-1/ctyun-multi-ip/quote", "POST"))
        self.assertFalse(allowed("tasks", "DELETE"))
        self.assertTrue(allowed("nk/proxy-config", "GET"))
        self.assertFalse(allowed("nk/proxy-config", "POST"))
        self.assertTrue(allowed("cloud/credentials/demo", "GET"))
    def test_inventory(self):
        sample=dict(provider="ctyun",accountId="a",region="r",instanceId="id",name="n",publicIp="8.8.8.8")
        rows=list(records([sample,dict(sample,publicIp="127.0.0.1"),dict(sample,publicIp=""),dict(sample,provider="aws")]))
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0].instance_id,"id")

    def test_same_name_across_accounts(self):
        sample=dict(provider="ctyun",accountId="a",region="r",instanceId="id",name="same",publicIp="8.8.8.8")
        entries=[sample,dict(sample,accountId="b",publicIp="1.1.1.1")]
        rows=list(records(entries))
        self.assertNotEqual(rows[0].name,rows[1].name)
        self.assertEqual(rows,list(reversed(list(records(entries[::-1])))))
