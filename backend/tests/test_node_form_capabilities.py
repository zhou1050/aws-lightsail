import unittest

from app.services import xiaov2board


class NodeFormCapabilitiesTest(unittest.TestCase):
    def test_catalog_is_derived_from_the_protocol_matrix(self):
        catalog = xiaov2board.v2node_form_capability_catalog()

        self.assertEqual(set(catalog["protocols"]), set(xiaov2board.PROTOCOL_FIELD_MATRIX))
        for protocol, matrix in xiaov2board.PROTOCOL_FIELD_MATRIX.items():
            with self.subTest(protocol=protocol):
                exposed = catalog["protocols"][protocol]
                self.assertEqual(exposed["tls_modes"], list(matrix["tls"]))
                self.assertEqual(exposed["networks"], list(matrix["networks"]))
                self.assertEqual(exposed["required"], list(matrix["required"]))
                self.assertEqual(exposed["special"], list(matrix["special"]))
                self.assertEqual(
                    exposed["submit_defaults"],
                    {"network": "tcp"} if not matrix["networks"] else {},
                )

    def test_quic_protocols_have_no_transport_and_fixed_public_listener(self):
        catalog = xiaov2board.v2node_form_capability_catalog()
        for protocol in ("hysteria2", "tuic"):
            with self.subTest(protocol=protocol):
                definition = catalog["protocols"][protocol]
                self.assertEqual(definition["networks"], [])
                self.assertEqual(definition["fixed_listen_ip"], "0.0.0.0")

    def test_hysteria_required_and_inapplicable_fields_follow_matrix(self):
        definition = xiaov2board.v2node_form_capability_catalog()["protocols"]["hysteria2"]
        self.assertEqual(definition["required"], ["up_mbps", "down_mbps"])
        self.assertNotIn("flow", definition["protocol_fields"])
        self.assertNotIn("cipher", definition["protocol_fields"])
        self.assertNotIn("encryption", definition["protocol_fields"])
        self.assertNotIn("congestion_control", definition["protocol_fields"])
        self.assertEqual(definition["protocol_fields"]["obfs_password"]["state"], "required")
        self.assertEqual(definition["protocol_fields"]["obfs_password"]["requires"], "obfs")

    def test_security_rules_encode_fixed_self_and_template_optional_reality(self):
        security = xiaov2board.v2node_form_capability_catalog()["security_rules"]
        allow_insecure = security["1"]["variants"]["self"]["allow_insecure"]
        self.assertEqual(allow_insecure["section"], "security")
        self.assertEqual(allow_insecure["state"], "fixed")
        self.assertEqual(allow_insecure["value"], "1")
        self.assertEqual(security["2"]["fields"]["dest"]["state"], "required")
        self.assertEqual(
            security["2"]["fields"]["dest"]["template_state"], "optional"
        )


if __name__ == "__main__":
    unittest.main()
