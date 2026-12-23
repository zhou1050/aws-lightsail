import unittest
from unittest.mock import patch

from app.services import program_inventory


class ProgramInventoryTest(unittest.IsolatedAsyncioTestCase):
    async def test_systemd_and_docker_metadata_is_allowlisted(self):
        async def read(_, command):
            if command.startswith("uname"):
                return 0, "Linux" if "-s" in command else "x86_64"
            if command.startswith("awk"):
                return 0, 'ID=debian\nVERSION_ID="12"\nPASSWORD=secret'
            if "list-units" in command:
                return 0, "v2node.service loaded active\nV2bX@test.service loaded active\nunrelated.service"
            if "systemctl show" in command:
                return 0, "ActiveState=active\nNRestarts=2\nFragmentPath=/etc/systemd/system/unit.service"
            if command.startswith("docker"):
                return 0, ('{"Names":"node","Image":"example/v2bx:v1.2.3","State":"running","Command":"secret"}\n'
                           '{"Names":"other","Image":"nginx:latest","State":"running"}')
            return 0, "/etc/v2node/config.json\n/etc/shadow"

        with patch.object(program_inventory, "read", side_effect=read):
            report = await program_inventory.scan(None)
        self.assertEqual(report["os"], {"ID": "debian", "VERSION_ID": "12"})
        self.assertEqual(len(report["services"]), 3)
        self.assertEqual(report["services"][-1]["version"], "v1.2.3")
        self.assertEqual(report["services"][1]["config_candidates"], ["/etc/v2node/config.json"])
        self.assertNotIn("secret", str(report))
        self.assertNotIn("/etc/shadow", str(report))

    async def test_unavailable_tools_are_distinct_from_empty_inventory(self):
        async def read(_, command):
            if command == "uname -s":
                return 0, "Linux"
            return 1, "permission denied"

        with patch.object(program_inventory, "read", side_effect=read):
            report = await program_inventory.scan(None)
        self.assertEqual((report["systemd"], report["docker"], report["services"]), ("unavailable", "unavailable", []))


class ProgramHistoryTest(unittest.TestCase):
    def test_duplicate_revisions_and_diff(self):
        from contextlib import asynccontextmanager
        from fastapi import HTTPException, Response
        from sqlalchemy import create_engine
        from sqlalchemy.orm import Session
        from app.database import Base
        from app.models import InstanceSetting, ServerOpsProfile, User
        from app.routers import program_inventory as router

        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)

        @asynccontextmanager
        async def connected(*_):
            yield None

        with Session(engine) as db:
            db.add(User(id=1, username="owner", password_hash="fixture"))
            db.flush()
            db.add(InstanceSetting(id=1, user_id=1, instance_name="fixture", region="fixture"))
            db.flush()
            db.add(ServerOpsProfile(id=1, setting_id=1, enrolled_host="fixture", ssh_port=22,
                                    ssh_user="fixture", fingerprint="fixture", aws_auth="saved"))
            db.commit()
            user = db.get(User, 1)
            first = {"system": "Linux", "architecture": "first", "services": []}
            second = dict(first, architecture="second")
            with patch.object(router.server_ops, "connection_options", return_value=()), patch.object(
                router.ssh, "connect", connected
            ), patch.object(program_inventory, "scan", side_effect=[first, dict(first), second]):
                from datetime import datetime
                for index in range(3):
                    self.assertEqual(router.scan_job(db, user, 1)[0], "succeeded")
                    if index == 0:
                        db.query(router.ProgramRevision).update({"observed_at": datetime(2000, 1, 1)})
                        db.commit()
                    elif index == 1:
                        self.assertGreater(db.query(router.ProgramRevision).one().observed_at.year, 2000)
            result = router.inventory(1, Response(), user, db)
            self.assertEqual(len(result["history"]), 2)
            self.assertEqual(result["history"][0]["changes"], {"architecture": {"before": "first", "after": "second"}})
            with self.assertRaises(HTTPException) as error:
                router.inventory(1, Response(), User(id=2), db)
            self.assertEqual(error.exception.status_code, 404)
