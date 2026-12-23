import unittest
import socket
from uuid import UUID

import httpx
from unittest.mock import patch

from fastapi import HTTPException, Request, Response
from pydantic import SecretStr
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.komari_models import KomariConnection
from app.models import User
from app.routers import komari as routes


class ConnectionTests(unittest.TestCase):
    def test_dry_run_save_and_require_new_key_for_changed_site(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        KomariConnection.__table__.create(engine)
        url = "https://fixture.example"
        body = routes.ConnectionInput(url=url, api_key=SecretStr("fixture-key"))
        user = User(id=1)
        with Session(engine) as db, patch.object(routes.komari, "credentials", return_value=(url, "fixture-key")), patch.object(
            routes.komari, "read", return_value=[{"uuid": "mock-node"}]
        ) as read:
            routes.check_connection(body, Request({"type": "http", "method": "POST"}), user, db)
            self.assertIsNone(db.get(KomariConnection, 1))
            routes.check_connection(body, Request({"type": "http", "method": "PUT"}), user, db)
            self.assertNotIn("fixture-key", db.get(KomariConnection, 1).key_encrypted)
            with self.assertRaises(HTTPException) as error:
                routes.check_connection(body.model_copy(update={"url": "https://another.example", "api_key": SecretStr("")}),
                                        Request({"type": "http", "method": "PUT"}), user, db)
            self.assertEqual(error.exception.status_code, 422)
            self.assertEqual(read.call_count, 4)
            original = db.get(KomariConnection, 1).key_encrypted
            read.side_effect = routes.komari.KomariError("access_denied")
            with self.assertRaises(HTTPException) as failed:
                routes.check_connection(body.model_copy(update={"api_key": SecretStr("wrong")}),
                                        Request({"type": "http", "method": "PUT"}), user, db)
            self.assertEqual(failed.exception.status_code, 502)
            self.assertEqual(db.get(KomariConnection, 1).key_encrypted, original)

            read.side_effect = None
            routes.check_connection(body.model_copy(update={"url": "https://another.example", "api_key": SecretStr("new-key")}),
                                    Request({"type": "http", "method": "PUT"}), user, db)
            self.assertEqual(db.get(KomariConnection, 1).url, "https://another.example")
            self.assertEqual(read.call_args.args[:2], ("https://another.example", "new-key"))

    def test_public_ip_pinning_and_redirect_block(self):
        def dns(*args, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443))]

        def response(request):
            self.assertEqual(request.url.host, "1.1.1.1")
            self.assertEqual(request.headers["host"], "fixture.example")
            self.assertEqual(request.extensions["sni_hostname"], "fixture.example")
            return httpx.Response(302, headers={"Location": "https://127.0.0.1"})

        client = httpx.Client(transport=httpx.MockTransport(response), follow_redirects=False)
        with patch.object(routes.komari.socket, "getaddrinfo", side_effect=dns), patch.object(httpx, "Client", return_value=client):
            with self.assertRaisesRegex(routes.komari.KomariError, "redirect_blocked"):
                routes.komari.read("https://fixture.example", "key", "/api/nodes")

    def test_reject_non_public_and_mixed_dns_before_connection(self):
        for local in ("127.0.0.1", "10.0.1.1", "169.254.169.254", "::1", "::ffff:127.0.0.1", "fc00::1", "224.0.0.1"):
            with self.subTest(address=local), patch.object(routes.komari.socket, "getaddrinfo", return_value=[
                (0, 0, 0, "", ("1.1.1.1", 443)), (0, 0, 0, "", (local, 443))
            ]), patch.object(httpx, "Client") as client:
                with self.assertRaisesRegex(routes.komari.KomariError, "non_public_address"):
                    routes.komari.read("https://fixture.example", "key", "/api/nodes")
                client.assert_not_called()

    def test_fake_ip_exception_is_exact_and_rejects_other_private_ranges(self):
        with patch.object(routes.komari.get_settings(), "komari_fake_ip_host", "monitor.example"):
            for host, port, address, allowed in (
                ("monitor.example", 443, "198.18.1.44", True),
                ("other.example", 443, "198.18.1.44", False),
                ("monitor.example", 8443, "198.18.1.44", False),
                ("monitor.example", 443, "192.168.1.44", False),
            ):
                with self.subTest(host=host, port=port, address=address), patch.object(
                    routes.komari.socket, "getaddrinfo", return_value=[(0, 0, 0, "", (address, port))]
                ):
                    if allowed:
                        self.assertEqual(routes.komari.public_ip(host, port), address)
                    else:
                        with self.assertRaisesRegex(routes.komari.KomariError, "non_public_address"):
                            routes.komari.public_ip(host, port)

    def test_unbound_node_metrics_only_for_visible_node(self):
        node = UUID(int=1)
        timestamp = routes.utcnow().isoformat()
        with patch.object(routes, "configured_site", return_value="https://fixture.example"), patch.object(
            routes, "visible_nodes", return_value={str(node): "test"}
        ), patch.object(routes.komari, "get", return_value=[{
            "uuid": str(node), "updated_at": timestamp, "cpu": {"usage": 12.5},
        }]) as read:
            result = routes.latest_node(node, Response(), User(id=1))
            self.assertEqual(result["status"], "recent")
            self.assertEqual(result["metrics"]["cpu_pct"], 12.5)
            with self.assertRaises(HTTPException) as missing:
                routes.latest_node(UUID(int=2), Response(), User(id=1))
            self.assertEqual(missing.exception.status_code, 404)
            read.assert_called_once_with("/api/recent/" + str(node))
