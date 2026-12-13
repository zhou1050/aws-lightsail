
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from app.services import collector, performance

class ReadConcurrencyTests(unittest.TestCase):
    def test_collector_regions_and_metrics_are_bounded_and_database_stays_on_caller(self):
        caller = threading.get_ident()
        lock = threading.Lock()
        active = {'scan': 0, 'metric': 0}
        peak = dict(active)
        def enter(kind):
            with lock:
                active[kind] += 1
                peak[kind] = max(peak[kind], active[kind])
            time.sleep(.02)
            with lock: active[kind] -= 1
        def scan(ak, sk, region):
            enter('scan')
            if region == 'r5': raise collector.ls.LightsailError('unavailable')
            return [{'name': 'same', 'region': region, 'state': 'running'}, {'name': 'second', 'region': region, 'state': 'running'}]
        def metrics(ak, sk, region, name, *args):
            enter('metric')
            if region == 'r1' and name == 'same': raise collector.ls.LightsailError('unavailable')
            return (int(region[1:])+1, 2, None)
        def db_work(*args, **kwargs):
            self.assertEqual(threading.get_ident(), caller)
        db = MagicMock()
        with patch.object(collector, 'get_credential_keys', return_value=('ak', 'sk')), patch.object(collector.ls, 'get_regions', return_value=[{'name': f'r{i}'} for i in range(6)]), patch.object(collector.ls, 'list_instances_in_region', side_effect=scan), patch.object(collector, '_fetch_instance_traffic', side_effect=metrics), patch.object(collector.known_ips, 'remember', side_effect=db_work), patch.object(collector, 'upsert_traffic', side_effect=db_work) as write, patch.object(collector, 'get_setting', return_value=None), patch.object(collector, 'effective_limit_gb', return_value=None), patch.object(collector, 'effective_auto_stop', return_value=False), patch.object(collector, '_maybe_send_traffic_warning', return_value=None), patch.object(collector.ls, 'stop_instance') as stop:
            count = collector._sync_credential(db, SimpleNamespace(id=1, username='owner'), SimpleNamespace(id=1))
        self.assertEqual(count, 9)
        self.assertEqual(write.call_count, 9)
        self.assertEqual(db.rollback.call_count, 1)
        stop.assert_not_called()
        self.assertGreater(peak['scan'], 1)
        self.assertGreater(peak['metric'], 1)
        self.assertLessEqual(max(peak.values()), 5)
        # Same name in different regions must never mix metrics.
        for call in write.call_args_list:
            self.assertEqual(call.args[-2], int(call.args[3][1:])+1)

    def test_performance_requests_share_global_four_worker_limit_and_keep_failures_isolated(self):
        lock = threading.Lock()
        active, peak = 0, 0
        now = datetime.now(timezone.utc)
        def fetch(**kwargs):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(.02)
            with lock: active -= 1
            if kwargs['metricName'] == 'DiskReadBytes': raise RuntimeError('private-detail')
            return {'metricData': [{'timestamp': now, kwargs['statistics'][0].lower(): 2}]}
        client = MagicMock()
        client.get_instance_metric_data.side_effect = fetch
        with patch.object(performance.ls, 'make_client', return_value=client), ThreadPoolExecutor(max_workers=2) as callers:
            results = list(callers.map(lambda _: performance.series('ak', 'sk', 'r', 'name', now, now, 300), range(2)))
        self.assertGreater(peak, 1)
        self.assertLessEqual(peak, 4)
        self.assertEqual(client.get_instance_metric_data.call_count, 10)
        for result in results:
            self.assertEqual(len(result['points']), 1)
            self.assertEqual(len(result['points'][0]), 5)
            self.assertIn('disk_read_bytes', result['errors'])
            self.assertNotIn('private-detail', str(result))
