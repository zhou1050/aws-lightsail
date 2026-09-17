import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import SniEntry, User
from app.routers import sni
from app.schemas import SniBatchCnReachabilityUpdate, SniBatchCreate, SniBatchIds
from app.services import sni_library


class SniBatchTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self.db = self.Session()
        self.user = User(id=1, username="admin", password_hash="hash", is_admin=True)
        self.db.add(self.user)
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def _entry(self, domain: str, **overrides) -> SniEntry:
        entry = SniEntry(user_id=self.user.id, domain=domain, **overrides)
        self.db.add(entry)
        self.db.commit()
        self.db.refresh(entry)
        return entry

    def test_batch_add_normalizes_deduplicates_and_skips_existing(self):
        self._entry("existing.example")
        background_tasks = BackgroundTasks()

        results = sni.batch_create_sni_entries(
            SniBatchCreate(
                domains=[
                    " Example.COM. ",
                    "example.com",
                    "existing.example",
                    "https://invalid.example",
                    "second.example",
                ]
            ),
            background_tasks,
            user=self.user,
            db=self.db,
        )

        self.assertEqual(
            [(item["domain"], item["status"]) for item in results],
            [
                ("example.com", "added"),
                ("example.com", "skipped"),
                ("existing.example", "skipped"),
                ("https://invalid.example", "invalid"),
                ("second.example", "added"),
            ],
        )
        self.assertEqual(
            {entry.domain for entry in self.db.query(SniEntry).all()},
            {"existing.example", "example.com", "second.example"},
        )

    def test_batch_add_over_limit_returns_400(self):
        with self.assertRaises(HTTPException) as raised:
            sni.batch_create_sni_entries(
                SniBatchCreate(domains=[f"sni-{index}.example" for index in range(51)]),
                BackgroundTasks(),
                user=self.user,
                db=self.db,
            )

        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(self.db.query(SniEntry).count(), 0)

    def test_batch_add_returns_pending_before_background_check_runs(self):
        background_tasks = BackgroundTasks()
        with patch.object(sni_library, "check_entries_in_background") as check_entries:
            results = sni.batch_create_sni_entries(
                SniBatchCreate(domains=["pending-one.example", "pending-two.example"]),
                background_tasks,
                user=self.user,
                db=self.db,
            )

        check_entries.assert_not_called()
        self.assertEqual(len(background_tasks.tasks), 1)
        self.assertEqual([item["status"] for item in results], ["added", "added"])
        self.assertTrue(
            all(entry.last_checked_at is None for entry in self.db.query(SniEntry).all())
        )

    def test_batch_check_marks_pending_and_queues_one_background_task(self):
        first = self._entry(
            "checked-one.example", last_checked_at=datetime.now(timezone.utc)
        )
        second = self._entry(
            "checked-two.example", last_checked_at=datetime.now(timezone.utc)
        )
        background_tasks = BackgroundTasks()
        with patch.object(sni_library, "check_entries_in_background") as check_entries:
            results = sni.batch_check_sni_entries(
                SniBatchIds(ids=[first.id, second.id]),
                background_tasks,
                user=self.user,
                db=self.db,
            )

        check_entries.assert_not_called()
        self.assertEqual(len(background_tasks.tasks), 1)
        self.assertEqual([item["status"] for item in results], ["added", "added"])
        self.db.refresh(first)
        self.db.refresh(second)
        self.assertIsNone(first.last_checked_at)
        self.assertIsNone(second.last_checked_at)

    def test_batch_delete_skips_bound_entry_and_deletes_the_rest(self):
        bound = self._entry(
            "bound.example", bound_node_type="v2node", bound_node_id=7
        )
        free = self._entry("free.example")

        results = sni.batch_delete_sni_entries(
            SniBatchIds(ids=[bound.id, free.id]), user=self.user, db=self.db
        )

        self.assertEqual(results[0]["status"], "skipped")
        self.assertIn("仍绑定节点", results[0]["reason"])
        self.assertEqual(results[1]["status"], "deleted")
        self.assertIsNotNone(self.db.get(SniEntry, bound.id))
        self.assertIsNone(self.db.get(SniEntry, free.id))

    def test_batch_cn_reachability_updates_multiple_entries(self):
        first = self._entry("cn-one.example")
        second = self._entry("cn-two.example")

        results = sni.batch_update_cn_reachability(
            SniBatchCnReachabilityUpdate(
                ids=[first.id, second.id], cn_reachable=True
            ),
            user=self.user,
            db=self.db,
        )

        self.assertEqual([item["status"] for item in results], ["added", "added"])
        self.db.refresh(first)
        self.db.refresh(second)
        self.assertIs(first.cn_reachable, True)
        self.assertIs(second.cn_reachable, True)
        self.assertIsNotNone(first.cn_marked_at)
        self.assertIsNotNone(second.cn_marked_at)

    def test_cross_page_batch_mark_updates_every_filtered_entry(self):
        matching = [self._entry(f"bulk-{index:02d}.example") for index in range(15)]
        unrelated = self._entry("unrelated.example")

        filtered = sni.list_sni_entries(
            qualification=None,
            binding="unbound",
            keyword="bulk-",
            user=self.user,
            db=self.db,
        )
        self.assertEqual(len(filtered), 15)

        results = sni.batch_update_cn_reachability(
            SniBatchCnReachabilityUpdate(
                ids=[entry.id for entry in filtered], cn_reachable=False
            ),
            user=self.user,
            db=self.db,
        )

        self.assertEqual(len(results), 15)
        for entry in matching:
            self.db.refresh(entry)
            self.assertIs(entry.cn_reachable, False)
        self.db.refresh(unrelated)
        self.assertIsNone(unrelated.cn_reachable)

    def test_background_checks_limit_concurrency_to_five(self):
        active = 0
        maximum = 0

        async def fake_to_thread(_function, *_args):
            nonlocal active, maximum
            active += 1
            maximum = max(maximum, active)
            await asyncio.sleep(0.01)
            active -= 1

        with patch.object(sni_library.asyncio, "to_thread", side_effect=fake_to_thread):
            asyncio.run(sni_library.check_entries_in_background(1, list(range(1, 21))))

        self.assertEqual(maximum, 5)

    def test_list_filters_combine_qualification_binding_and_keyword(self):
        automatic_pass = {
            "tls13_ok": True,
            "http2_ok": True,
            "is_redirect": False,
            "reachable_from_host": True,
            "chain_valid": True,
            "cert_expires_at": datetime.now(timezone.utc) + timedelta(days=30),
            "last_checked_at": datetime.now(timezone.utc),
            "cn_reachable": True,
        }
        expected = self._entry(
            "good-alpha.example",
            **automatic_pass,
            bound_node_type="v2node",
            bound_node_id=7,
        )
        self._entry("good-beta.example", **automatic_pass)
        self._entry(
            "pending-alpha.example",
            bound_node_type="v2node",
            bound_node_id=8,
        )
        self._entry(
            "bad-alpha.example",
            tls13_ok=False,
            http2_ok=True,
            is_redirect=False,
            reachable_from_host=True,
            cert_expires_at=datetime.now(timezone.utc) + timedelta(days=30),
            last_checked_at=datetime.now(timezone.utc),
            cn_reachable=True,
            bound_node_type="v2node",
            bound_node_id=9,
        )

        results = sni.list_sni_entries(
            qualification="qualified",
            binding="bound",
            keyword="ALPHA",
            user=self.user,
            db=self.db,
        )

        self.assertEqual([entry.id for entry in results], [expected.id])


if __name__ == "__main__":
    unittest.main()
