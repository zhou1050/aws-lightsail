import unittest
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app.database import Base
from app.models import User, AwsCredential, DailyTrafficUsage
from app.services import daily_traffic, billing, collector, billing_snapshots
from botocore.exceptions import ClientError


class DailyTrafficTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 5, 2, tzinfo=timezone.utc)
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.user = User(id=1, username="admin", password_hash="hash", is_admin=True)
        self.db.add(self.user)
        for cid in [2, 3]:
            self.db.add(AwsCredential(id=cid, user_id=1, account_label="label" + str(cid), access_key_id_enc="enc", secret_access_key_enc="enc"))
        self.db.commit()
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)

    def test_beijing_midnight_and_seven_day_range(self):
        points = [
            {"timestamp": datetime(2026, 12, 4, 15, tzinfo=timezone.utc), "network_in_bytes": 10, "network_out_bytes": 20},
            {"timestamp": datetime(2026, 12, 4, 16, tzinfo=timezone.utc), "network_in_bytes": 30, "network_out_bytes": 40},
            {"timestamp": self.now + timedelta(hours=1), "network_in_bytes": 500},
            {"timestamp": self.now - timedelta(days=8), "network_in_bytes": 500},
        ]
        self.assertEqual(daily_traffic.group_days(points, self.now), {"2026-12-04": (10, 20), "2026-12-05": (30, 40)})

    def test_late_old_collection_does_not_overwrite_newer_data(self):
        daily_traffic.upsert_days(self.db,1,2,"region","same",{"2026-12-05":(100,200)},self.now)
        self.db.commit()
        daily_traffic.upsert_days(self.db,1,2,"region","same",{"2026-12-05":(10,20)},self.now-timedelta(minutes=5))
        self.db.commit()
        row=self.db.query(DailyTrafficUsage).one()
        self.assertEqual(row.network_in_bytes,100)
        self.assertEqual(row.network_out_bytes,200)

    def test_month_boundary_keeps_china_day(self):
        now = datetime(2026, 12, 1, 1, tzinfo=timezone.utc)
        grouped = daily_traffic.group_days([{"timestamp": datetime(2026, 11, 30, 16, tzinfo=timezone.utc), "network_in_bytes": 10}], now)
        self.assertEqual(grouped, {"2026-12-01": (10, 0)})

    def test_no_points_is_missing_not_zero(self):
        self.assertEqual(daily_traffic.group_days([], self.now), {})
        self.assertEqual(daily_traffic.summary(self.db, self.user, self.now)["days"], [])

    def test_repeat_collection_overwrites_and_credentials_stay_separate(self):
        gb = 1024 ** 3
        daily_traffic.upsert_days(self.db, 1, 2, "region", "same", {"2026-12-05": (gb, gb)}, self.now)
        self.db.commit()
        daily_traffic.upsert_days(self.db, 1, 2, "region", "same", {"2026-12-05": (2*gb, gb)}, self.now)
        daily_traffic.upsert_days(self.db, 1, 3, "region", "same", {"2026-12-05": (4*gb, gb)}, self.now)
        self.db.commit()
        summary = daily_traffic.summary(self.db, self.user, self.now)
        self.assertEqual(self.db.query(DailyTrafficUsage).count(), 2)
        self.assertEqual(summary["days"][0]["total_gb"], 8)
        self.assertEqual(summary["days"][0]["instance_count"], 2)
        self.assertEqual([(r["credential_id"],r["total_gb"]) for r in summary["by_credential"]], [(2,3),(3,5)])
        self.assertEqual(summary["last_synced_at"].utcoffset().total_seconds(), 0)
        self.assertEqual(daily_traffic.summary(self.db, SimpleNamespace(id=99,credentials=[]),self.now)["days"], [])


class CollectorMetricTests(unittest.TestCase):
    def test_daily_failure_keeps_monthly_readings(self):
        with patch.object(collector.ls,"get_metric_sum_bytes",side_effect=[10,20]), patch.object(collector.ls,"get_metric_series",side_effect=collector.ls.LightsailError("unavailable")):
            now = datetime.now(timezone.utc)
            self.assertEqual(collector._fetch_instance_traffic("ak","sk","region","name",now-timedelta(days=2),now), (10,20,None))

    def test_daily_uses_hourly_seven_day_window(self):
        now = datetime(2026,12,5,2,tzinfo=timezone.utc)
        with patch.object(collector.ls,"get_metric_sum_bytes",side_effect=[10,20]), patch.object(collector.ls,"get_metric_series",return_value=[]) as series:
            result = collector._fetch_instance_traffic("ak","sk","region","name",now-timedelta(days=2),now)
        self.assertEqual(series.call_args.args[-1],3600)
        self.assertEqual(series.call_args.args[4],daily_traffic.daily_start(now)-timedelta(days=6))
        self.assertEqual(result,(10,20,{}))

    def test_collection_parallelizes_aws_only_and_keeps_database_on_main_thread(self):
        active = 0
        peak = 0
        guard = threading.Lock()
        main_thread = threading.get_ident()
        def fetch(*args):
            nonlocal active, peak
            with guard:
                active += 1
                peak = max(active, peak)
            time.sleep(0.02)
            with guard:
                active -= 1
            return (0, 0, {})
        db = MagicMock()
        def commit():
            self.assertEqual(threading.get_ident(), main_thread)
        db.commit.side_effect = commit
        with patch.object(collector,"get_credential_keys",return_value=("ak","sk")), \
             patch.object(collector.ls,"get_regions",return_value=[{"name":"region"}]), \
             patch.object(collector.ls,"list_instances_in_region",return_value=[{"name":str(i),"state":"running"} for i in range(12)]), \
             patch.object(collector,"_fetch_instance_traffic",side_effect=fetch), \
             patch.object(collector,"upsert_traffic"), \
             patch.object(collector,"get_setting",return_value=None), \
             patch.object(collector,"effective_limit_gb",return_value=None), \
             patch.object(collector,"effective_auto_stop",return_value=False), \
             patch.object(collector.ls,"stop_instance") as stop:
            count=collector._sync_credential(db,SimpleNamespace(id=1,username="admin"),SimpleNamespace(id=2))
        self.assertEqual(count,12)
        self.assertEqual(peak,5)
        self.assertEqual(db.commit.call_count,12)
        stop.assert_not_called()

    def test_scheduler_is_five_minutes_and_does_not_overlap(self):
        with patch.object(collector,"_scheduler",None), patch.object(collector,"BackgroundScheduler") as scheduler, patch.object(collector,"get_settings",return_value=SimpleNamespace(collect_interval_minutes=5,ip_monitor_interval_minutes=2)):
            collector.start_scheduler()
            traffic = next(c for c in scheduler.return_value.add_job.call_args_list if c.kwargs.get("id")=="traffic_collector")
            self.assertEqual(traffic.kwargs["minutes"],5)
            self.assertEqual(traffic.kwargs["max_instances"],1)
            self.assertTrue(traffic.kwargs["coalesce"])


class CreditOnlyTests(unittest.TestCase):
    def test_auto_credits_does_not_query_paid_cost_explorer(self):
        session = MagicMock()
        clients = {}
        session.client.side_effect = lambda name, **kwargs: clients.setdefault(name,MagicMock())
        clients["sts"] = MagicMock()
        clients["sts"].get_caller_identity.return_value = {"Account":"123456789012"}
        clients["organizations"] = MagicMock()
        clients["organizations"].describe_organization.return_value = {"Organization":{"MasterAccountId":"999999999999"}}
        with patch.object(billing.boto3,"Session",return_value=session), patch.object(billing,"_balances",return_value=[]), patch.object(billing,"_free_tier_plan",return_value=None), patch.object(billing,"_monthly_costs") as costs:
            result = billing.query_credits("ak","sk")
        costs.assert_not_called()
        self.assertNotIn("ce",clients)
        self.assertEqual(result["organization_role"],"member")
        self.assertFalse(result["cash_balance_available"])
        self.assertIsNone(result["free_tier"])

    def test_member_plan_error_is_not_fabricated_zero(self):
        session=MagicMock()
        session.client.return_value.get_caller_identity.return_value={"Account":"123456789012"}
        with patch.object(billing.boto3,"Session",return_value=session), patch.object(billing,"_balances",side_effect=ClientError({"Error":{"Code":"AccessDeniedException"}},"GetCredits")), patch.object(billing,"_free_tier_plan",side_effect=ClientError({"Error":{"Code":"AccessDeniedException"}},"GetAccountPlanState")):
            result=billing.query_account("ak","sk",include_costs=False)
        self.assertIsNone(result["balances"])
        self.assertIsNone(result["free_tier"])
        self.assertTrue(result["credit_error"])
        self.assertTrue(result["free_tier_error"])



class BillingSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.db=Session(self.engine)
        self.user=User(id=1,username="admin",password_hash="hash",is_admin=True)
        self.cred=AwsCredential(id=2,user_id=1,access_key_id_enc="enc-ak",secret_access_key_enc="enc-sk")
        self.db.add_all([self.user,self.cred])
        self.db.commit()
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)

    def test_persistent_snapshot_and_credential_change_invalidation(self):
        from decimal import Decimal
        result={"queried_at":datetime.now(timezone.utc),"cost_query_performed":True,"costs":[{"month":"2026-11","net":Decimal("12.34")}]}
        billing_snapshots.save(self.db,1,self.cred,result)
        self.db.commit()
        self.db.expire_all()
        saved=billing_snapshots.read(self.db,1,self.cred)
        self.assertEqual(saved["costs"][0]["net"],"12.34")
        self.assertTrue(billing_snapshots.recent(saved))
        self.assertFalse(billing_snapshots.read(self.db,99,self.cred)["cached"])
        self.cred.secret_access_key_enc="new-key"
        self.assertFalse(billing_snapshots.read(self.db,1,self.cred)["cached"])

    def test_homepage_reads_never_call_aws_and_manual_query_reuses_recent_result(self):
        from fastapi import Response
        from app.routers import credentials
        result={"queried_at":datetime.now(timezone.utc),"cost_query_performed":True,"costs":[],"balances":[],"free_tier":None}
        with patch.object(credentials,"_owned_credential",return_value=(self.cred,"ak","sk")), patch.object(billing,"query_credits",return_value=result) as query:
            empty=credentials.credit_balance(2,Response(),user=self.user,db=self.db)
            self.assertFalse(empty["cached"])
            query.assert_not_called()
            credentials.query_billing(2,Response(),user=self.user,db=self.db)
            query.assert_called_once_with("ak","sk",include_costs=True)
            for _ in range(3):
                self.assertTrue(credentials.credit_balance(2,Response(),user=self.user,db=self.db)["cached"])
            credentials.query_billing(2,Response(),user=self.user,db=self.db)
            self.assertEqual(query.call_count,1)
