import copy
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import SniEntry, User
from app.routers import sni
from app.schemas import SniBindingUpdate
from app.services import xiaov2board


class NodeSniSelectionTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite:///:memory:')
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()
        self.user = User(id=1, username='admin', password_hash='test', is_admin=True)
        self.db.add(self.user)
        now = datetime.now(timezone.utc)
        self.entry = SniEntry(user_id=1, domain='user-supplied.invalid', tls13_ok=True,
                              http2_ok=True, is_redirect=False, reachable_from_host=True,
                              chain_valid=True,
                              cn_reachable=True, last_checked_at=now,
                              cert_expires_at=now + timedelta(days=30))
        self.old = SniEntry(user_id=1, domain='previous.invalid', bound_node_id=9,
                            bound_node_type='v2node')
        self.db.add_all([self.entry, self.old])
        self.db.commit()
        self.node = dict(id=9, type='v2node', group_id=[1], name='fixture', host='192.0.2.9',
                         port=443, server_port=443, protocol='vless', tls=2, network='tcp',
                         disable_sni=0, zero_rtt_handshake=0, rate=1,
                         tls_settings={'server_name': 'previous.invalid', 'dest': 'previous.invalid', 'xver': 0})

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_selected_sni_uses_existing_bind_route_and_persists_single_binding(self):
        # Contract: V2nodeController.php save(): full required fields; never change server_port.
        def save_panel(client, auth, config, node_type, payload):
            self.assertEqual(node_type, 'v2node')
            self.assertTrue(xiaov2board.V2NODE_REQUIRED_FIELDS.issubset(payload))
            self.assertEqual(payload['server_port'], self.node['server_port'])
            for field in xiaov2board.V2NODE_REQUIRED_FIELDS:
                self.assertEqual(payload[field], self.node[field])
            self.assertEqual(payload['tls_settings'], {
                'dest': self.entry.domain, 'server_name': self.entry.domain, 'xver': 0,
            })
        config = xiaov2board.RuntimeConfig(True, 'https://panel.invalid', 'admin', 'a', 'p', True, 'test')
        with (patch.object(xiaov2board, 'list_nodes', return_value=[copy.deepcopy(self.node)]),
              patch.object(xiaov2board, 'runtime_config', return_value=config),
              patch.object(xiaov2board, '_auth', return_value='test'),
              patch.object(xiaov2board, '_nodes', return_value=[copy.deepcopy(self.node)]),
              patch.object(xiaov2board, '_save_node', side_effect=save_panel) as saved):
            result = sni.bind_sni_entry(self.entry.id, SniBindingUpdate(node_id=9), self.user, self.db)
        self.db.expire_all()
        self.assertEqual(result.bound_node_id, 9)
        self.assertEqual(self.db.get(SniEntry, self.entry.id).bound_node_type, 'v2node')
        self.assertIsNone(self.db.get(SniEntry, self.old.id).bound_node_id)
        saved.assert_called_once()

    def test_existing_binding_conflict_does_not_change_panel(self):
        self.entry.bound_node_type = 'v2node'
        self.entry.bound_node_id = 88
        self.db.commit()
        with patch.object(xiaov2board, 'update_node') as update:
            with self.assertRaises(HTTPException) as error:
                sni.bind_sni_entry(self.entry.id, SniBindingUpdate(node_id=9), self.user, self.db)
        self.assertEqual(error.exception.status_code, 409)
        update.assert_not_called()
        self.assertEqual(self.entry.bound_node_id, 88)
