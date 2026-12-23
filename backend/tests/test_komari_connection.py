import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException, Request
from pydantic import SecretStr
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.komari_models import KomariConnection
from app.models import User
from app.routers import komari as routes


class ConnectionTests(unittest.TestCase):
    def test_dry_run_save_and_reject_unapproved_address(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        KomariConnection.__table__.create(engine)
        url = "https://fixture.example"
        body = routes.ConnectionInput(url=url, api_key=SecretStr("fixture-key"))
        user = User(id=1)
        with Session(engine) as db, patch.object(routes, "get_settings", return_value=SimpleNamespace(komari_url=url)), patch.object(
            routes.komari, "read", return_value=[{"uuid": "mock-node"}]
        ) as read:
            routes.check_connection(body, Request({"type": "http", "method": "POST"}), user, db)
            self.assertIsNone(db.get(KomariConnection, 1))
            routes.check_connection(body, Request({"type": "http", "method": "PUT"}), user, db)
            self.assertNotIn("fixture-key", db.get(KomariConnection, 1).key_encrypted)
            with self.assertRaises(HTTPException) as error:
                routes.check_connection(body.model_copy(update={"url": "https://unapproved.example"}),
                                        Request({"type": "http", "method": "PUT"}), user, db)
            self.assertEqual(error.exception.status_code, 422)
            self.assertEqual(read.call_count, 2)
            original = db.get(KomariConnection, 1).key_encrypted
            read.side_effect = routes.komari.KomariError("access_denied")
            with self.assertRaises(HTTPException) as failed:
                routes.check_connection(body.model_copy(update={"api_key": SecretStr("wrong")}),
                                        Request({"type": "http", "method": "PUT"}), user, db)
            self.assertEqual(failed.exception.status_code, 502)
            self.assertEqual(db.get(KomariConnection, 1).key_encrypted, original)
