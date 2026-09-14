import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import OperationLog, User
from app.routers import logs
from app.services import collector, ip_monitor


class MonitorStatusChangeLogTest(unittest.TestCase):
    def test_status_change_is_logged_but_unchanged_rounds_are_not(self):
        setting = SimpleNamespace(
            user_id=1,
            region="ap-northeast-1",
            instance_name="jp-node",
            monitor_status="healthy",
            monitor_failures=0,
            monitor_message="TCP 可达",
        )
        db = MagicMock()

        def become_blocked(_db, current, _panel_nodes):
            current.monitor_status = "blocked"
            current.monitor_failures = 3
            current.monitor_message = "TCP 203.0.113.4:443 不可达"

        def stay_blocked(_db, current, _panel_nodes):
            current.monitor_failures = 4
            current.monitor_message = "TCP 203.0.113.4:443 仍不可达"

        with patch.object(ip_monitor, "_check_one_impl", side_effect=become_blocked):
            ip_monitor._check_one(db, setting, [])

        status_log = db.add.call_args.args[0]
        self.assertIsInstance(status_log, OperationLog)
        self.assertEqual(status_log.action, "monitor_status_change")
        self.assertEqual(status_log.status, "blocked")
        self.assertIn("healthy → blocked", status_log.message)
        self.assertIn("连续失败 3", status_log.message)
        self.assertIn("TCP 203.0.113.4:443 不可达", status_log.message)

        with patch.object(ip_monitor, "_check_one_impl", side_effect=stay_blocked):
            ip_monitor._check_one(db, setting, [])

        self.assertEqual(db.add.call_count, 1)


class OperationLogQueryTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self.db = self.Session()
        self.admin = User(
            id=1,
            username="admin",
            password_hash="hash",
            is_admin=True,
        )
        self.user = User(
            id=2,
            username="alice",
            password_hash="hash",
            is_admin=False,
        )
        other = User(
            id=3,
            username="bob",
            password_hash="hash",
            is_admin=False,
        )
        self.db.add_all([self.admin, self.user, other])
        now = datetime.now(timezone.utc)
        self.db.add_all(
            [
                OperationLog(
                    id=1,
                    user_id=2,
                    action="create_instance",
                    region="ap-northeast-1",
                    target="jp-node",
                    status="success",
                    message="创建东京节点",
                    created_at=now - timedelta(minutes=3),
                ),
                OperationLog(
                    id=2,
                    user_id=2,
                    action="change_ip",
                    region="ap-northeast-1",
                    target="jp-node",
                    status="error",
                    message="地址同步失败",
                    created_at=now - timedelta(minutes=2),
                ),
                OperationLog(
                    id=3,
                    user_id=2,
                    action="replace_instance",
                    region="ap-southeast-1",
                    target="sg-node",
                    status="success",
                    message="迁移完成",
                    created_at=now - timedelta(minutes=1),
                ),
                OperationLog(
                    id=4,
                    user_id=3,
                    action="create_instance",
                    region="us-west-2",
                    target="other-node",
                    status="success",
                    message="别人的实例",
                    created_at=now,
                ),
            ]
        )
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def _query(self, user, **overrides):
        values = {
            "action": None,
            "status": None,
            "region": None,
            "target": None,
            "keyword": None,
            "start_time": None,
            "end_time": None,
            "limit": 50,
            "offset": 0,
            "user": user,
            "db": self.db,
        }
        values.update(overrides)
        return logs.list_operation_logs(**values)

    def test_filters_and_pagination(self):
        filtered = self._query(
            self.admin,
            action="change_ip",
            status="error",
            region="ap-northeast-1",
            target="jp-node",
            keyword="同步",
        )
        self.assertEqual(filtered.total, 1)
        self.assertEqual([row.id for row in filtered.items], [2])

        page = self._query(self.admin, limit=2, offset=1)
        self.assertEqual(page.total, 4)
        self.assertEqual([row.id for row in page.items], [3, 2])
        self.assertEqual(page.limit, 2)
        self.assertEqual(page.offset, 1)

    def test_non_admin_cannot_read_other_users_logs(self):
        result = self._query(self.user)

        self.assertEqual(result.total, 3)
        self.assertEqual({row.user_id for row in result.items}, {2})
        self.assertNotIn(4, {row.id for row in result.items})


class OperationLogCleanupTest(unittest.TestCase):
    def test_cleanup_only_deletes_rows_older_than_retention(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine)
        now = datetime(2026, 9, 14, tzinfo=timezone.utc)
        db = Session()
        db.add(User(id=1, username="admin", password_hash="hash", is_admin=True))
        db.add_all(
            [
                OperationLog(
                    id=1,
                    user_id=1,
                    action="old",
                    status="success",
                    created_at=now - timedelta(days=91),
                ),
                OperationLog(
                    id=2,
                    user_id=1,
                    action="recent",
                    status="success",
                    created_at=now - timedelta(days=89),
                ),
            ]
        )
        db.commit()

        with (
            patch.object(collector, "SessionLocal", return_value=db),
            patch.object(
                collector,
                "get_settings",
                return_value=SimpleNamespace(operation_log_retention_days=90),
            ),
        ):
            deleted = collector.cleanup_operation_logs(now=now)

        verify = Session()
        try:
            self.assertEqual(deleted, 1)
            self.assertEqual(
                [row.action for row in verify.query(OperationLog).order_by(OperationLog.id)],
                ["recent"],
            )
        finally:
            verify.close()
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
