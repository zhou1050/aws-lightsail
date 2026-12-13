
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from app.database import Base, get_db
from app.deps import get_current_user
from app.models import AwsCredential, InstanceSetting, OperationLog, User
from app.routers import instances
from app.schemas import BatchTrafficLimitsUpdate

class BatchTrafficLimitTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.db.add_all([User(id=1, username='owner', password_hash='unused'), User(id=2, username='other', password_hash='unused')])
        self.db.flush()
        self.db.add_all([AwsCredential(id=i, user_id=i, access_key_id_enc='unused', secret_access_key_enc='unused') for i in [1, 2]])
        self.db.commit()
        self.user = SimpleNamespace(id=1)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def payload(self, count=1):
        return {'items': [dict(credential_id=1, region='ap-northeast-1', name=f'node-{i}', monthly_limit_gb=486.4+i, auto_stop_on_limit=i % 2 == 0) for i in range(count)]}

    def test_200_devices_one_commit_two_reads_and_no_aws(self):
        reads, commits = [], []
        def record(conn, cursor, statement, parameters, context, many):
            if statement.lstrip().upper().startswith('SELECT'): reads.append(statement)
        event.listen(self.engine, 'before_cursor_execute', record)
        event.listen(self.db, 'after_commit', lambda session: commits.append(1))
        with patch.object(instances.ls, 'get_instance') as aws:
            result = instances.batch_update_traffic_limits(BatchTrafficLimitsUpdate(**self.payload(200)), self.user, self.db)
        aws.assert_not_called()
        self.assertEqual(len(reads), 2)
        self.assertEqual(len(commits), 1)
        self.assertEqual(len(result.items), 200)
        self.assertEqual(self.db.query(InstanceSetting).count(), 200)
        self.assertEqual(self.db.query(OperationLog).count(), 1)
        self.assertEqual(self.db.query(InstanceSetting).filter_by(instance_name='node-199').one().monthly_limit_gb, 685.4)

    def test_update_is_idempotent_and_keeps_unrelated_settings(self):
        self.db.add(InstanceSetting(user_id=1, credential_id=1, region='ap-northeast-1', instance_name='node-0', note='keep', monitor_enabled=True, auto_change_ip=False, root_password_enc='encrypted-keep'))
        self.db.add(InstanceSetting(user_id=2, credential_id=2, region='ap-northeast-1', instance_name='node-0', monthly_limit_gb=22))
        self.db.commit()
        body = BatchTrafficLimitsUpdate(**self.payload())
        for _ in range(2): instances.batch_update_traffic_limits(body, self.user, self.db)
        own = self.db.query(InstanceSetting).filter_by(user_id=1).one()
        self.assertEqual((own.note, own.monitor_enabled, own.root_password_enc), ('keep', True, 'encrypted-keep'))
        self.assertEqual(self.db.query(InstanceSetting).filter_by(user_id=2).one().monthly_limit_gb, 22)

    def test_foreign_or_missing_credential_rejects_entire_batch_before_writes(self):
        for credential_id in [2, 999]:
            payload = self.payload(2)
            payload['items'][1]['credential_id'] = credential_id
            with self.assertRaises(HTTPException) as error:
                instances.batch_update_traffic_limits(BatchTrafficLimitsUpdate(**payload), self.user, self.db)
            self.assertEqual(error.exception.status_code, 403)
            self.assertEqual(self.db.query(InstanceSetting).count(), 0)

    def test_duplicate_identity_is_rejected_but_other_region_is_independent(self):
        payload = self.payload()
        payload['items'].append(dict(payload['items'][0]))
        with self.assertRaises(HTTPException):
            instances.batch_update_traffic_limits(BatchTrafficLimitsUpdate(**payload), self.user, self.db)
        self.assertEqual(self.db.query(InstanceSetting).count(), 0)
        payload['items'][1]['region'] = 'ap-east-1'
        instances.batch_update_traffic_limits(BatchTrafficLimitsUpdate(**payload), self.user, self.db)
        self.assertEqual(self.db.query(InstanceSetting).count(), 2)

    def test_validation_bounds_and_nonfinite_values(self):
        self.assertEqual(len(BatchTrafficLimitsUpdate(**self.payload(500)).items), 500)
        for count in [0, 501]:
            with self.assertRaises(ValidationError): BatchTrafficLimitsUpdate(**self.payload(count))
        for value in [0, -1, float('inf'), float('nan')]:
            payload = self.payload()
            payload['items'][0]['monthly_limit_gb'] = value
            with self.assertRaises(ValidationError): BatchTrafficLimitsUpdate(**payload)

    def test_commit_failure_rolls_back_all_settings_and_audit(self):
        with patch.object(self.db, 'commit', side_effect=RuntimeError('commit unavailable')):
            with self.assertRaises(RuntimeError):
                instances.batch_update_traffic_limits(BatchTrafficLimitsUpdate(**self.payload(200)), self.user, self.db)
        self.assertEqual(self.db.query(InstanceSetting).count(), 0)
        self.assertEqual(self.db.query(OperationLog).count(), 0)

    def test_http_route_and_response_do_not_include_secret_fields(self):
        app = FastAPI()
        app.include_router(instances.router)
        app.dependency_overrides[get_db] = lambda: self.db
        app.dependency_overrides[get_current_user] = lambda: self.user
        with TestClient(app) as client:
            response = client.patch('/instances/batch/traffic-limits', json=self.payload(2))
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), self.payload(2))
            response = client.patch('/instances/batch/traffic-limits', json={'items': []})
            self.assertEqual(response.status_code, 422)

    def test_slow_commit_does_not_block_health_on_event_loop(self):
        import asyncio
        import threading
        import httpx
        app = FastAPI()
        app.include_router(instances.router)
        app.dependency_overrides[get_db] = lambda: self.db
        app.dependency_overrides[get_current_user] = lambda: self.user
        started, release, finished = threading.Event(), threading.Event(), threading.Event()
        @app.get('/health')
        async def health(): return {'status': 'ok'}
        def before_commit(session):
            started.set()
            release.wait(2)
        event.listen(self.db, 'before_commit', before_commit)
        event.listen(self.db, 'after_commit', lambda session: finished.set())
        async def scenario():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
                saving = asyncio.create_task(client.patch('/instances/batch/traffic-limits', json=self.payload(2)))
                try:
                    self.assertTrue(await asyncio.to_thread(started.wait, 1))
                    response = await client.get('/health')
                    self.assertEqual(response.status_code, 200)
                    self.assertFalse(finished.is_set(), 'health must return before the slow database commit')
                finally:
                    release.set()
                self.assertEqual((await saving).status_code, 200)
        asyncio.run(scenario())

    def test_failure_after_sql_flush_rolls_back_already_written_rows(self):
        def fail_after_flush(session, flush_context):
            raise RuntimeError('failure after SQL writes')
        event.listen(self.db, 'after_flush', fail_after_flush)
        try:
            with self.assertRaises(RuntimeError):
                instances.batch_update_traffic_limits(BatchTrafficLimitsUpdate(**self.payload(200)), self.user, self.db)
        finally:
            event.remove(self.db, 'after_flush', fail_after_flush)
        self.assertEqual(self.db.query(InstanceSetting).count(), 0)
        self.assertEqual(self.db.query(OperationLog).count(), 0)
