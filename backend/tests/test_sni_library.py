import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from app.models import SniEntry
from app.services import sni_library


def qualified_entry(**overrides):
    values = {
        "id": 1,
        "user_id": 1,
        "domain": "fixture-sni.invalid",
        "tls13_ok": True,
        "http2_ok": True,
        "is_redirect": False,
        "ocsp_stapling": False,
        "reachable_from_host": True,
        "chain_valid": True,
        "cert_expires_at": datetime.now(timezone.utc) + timedelta(days=30),
        "last_checked_at": datetime.now(timezone.utc),
        "cn_reachable": True,
    }
    values.update(overrides)
    return SniEntry(**values)


class SniQualificationTests(unittest.TestCase):
    def test_automatic_passes_but_cn_unverified_is_not_qualified(self):
        entry = qualified_entry(cn_reachable=None)

        self.assertTrue(sni_library.automatic_checks_ok(entry))
        self.assertFalse(sni_library.is_qualified(entry))
        self.assertEqual(sni_library.qualification_status(entry), "cn_unverified")

    def test_redirect_tls12_and_no_h2_are_each_unqualified(self):
        cases = (
            {"tls_version": "TLSv1.3", "alpn": "h2", "redirect": True},
            {"tls_version": "TLSv1.2", "alpn": "h2", "redirect": False},
            {"tls_version": "TLSv1.3", "alpn": "http/1.1", "redirect": False},
        )
        for case in cases:
            with (
                self.subTest(case=case),
                patch.object(sni_library, "_resolve_public_addresses", return_value=["203.0.113.1"]),
                patch.object(
                    sni_library,
                    "_tls_probe",
                    return_value={
                        "tls_version": case["tls_version"],
                        "alpn": case["alpn"],
                        "latency_ms": 20.0,
                        "cert_expires_at": datetime.now(timezone.utc) + timedelta(days=30),
                    },
                ),
                patch.object(
                    sni_library,
                    "_redirects_to_other_domain",
                    return_value=case["redirect"],
                ),
                patch.object(sni_library, "_has_ocsp_stapling", return_value=True),
                patch.object(
                    sni_library, "_verify_certificate_chain", return_value=(True, None)
                ),
            ):
                result = sni_library.check_domain("fixture-sni.invalid")

            self.assertFalse(sni_library.automatic_checks_ok(result))

    def test_untrusted_chain_is_unqualified(self):
        with (
            patch.object(sni_library, "_resolve_public_addresses", return_value=["203.0.113.1"]),
            patch.object(
                sni_library,
                "_tls_probe",
                return_value={
                    "tls_version": "TLSv1.3",
                    "alpn": "h2",
                    "latency_ms": 20.0,
                    "cert_expires_at": datetime.now(timezone.utc) + timedelta(days=30),
                },
            ),
            patch.object(sni_library, "_redirects_to_other_domain", return_value=False),
            patch.object(sni_library, "_has_ocsp_stapling", return_value=True),
            patch.object(
                sni_library,
                "_verify_certificate_chain",
                return_value=(False, "self-signed certificate"),
            ),
        ):
            result = sni_library.check_domain("fixture-sni.invalid")

        self.assertFalse(result["chain_valid"])
        self.assertEqual(result["chain_issue"], "self-signed certificate")
        self.assertFalse(sni_library.automatic_checks_ok(result))

    def test_probe_failure_is_unknown_instead_of_unqualified(self):
        result = {
            "reachable_from_host": None,
            "tls13_ok": None,
            "http2_ok": None,
            "is_redirect": None,
            "cert_expires_at": None,
        }

        self.assertIsNone(sni_library.automatic_checks_ok(result))
        entry = qualified_entry(
            tls13_ok=None,
            http2_ok=None,
            is_redirect=None,
            reachable_from_host=None,
            cert_expires_at=None,
            check_error="连接超时",
        )
        self.assertEqual(sni_library.qualification_status(entry), "unverified")


class SniPublicDnsTests(unittest.TestCase):
    def test_reserved_or_private_public_dns_answer_rejects_with_all_checks_unknown(self):
        for address in ("198.18.1.10", "10.0.0.8"):
            with (
                self.subTest(address=address),
                patch.object(sni_library, "_query_public_dns", return_value=[address]),
            ):
                result = sni_library.check_domain("fixture-sni.invalid")

            self.assertIn("非公网地址", result["error"])
            for field in (
                "tls13_ok",
                "http2_ok",
                "is_redirect",
                "ocsp_stapling",
                "reachable_from_host",
                "chain_valid",
                "chain_issue",
                "latency_ms",
                "cert_expires_at",
            ):
                self.assertIsNone(result[field])

    def test_public_dns_answer_allows_normal_probe(self):
        expires_at = datetime.now(timezone.utc) + timedelta(days=30)
        with (
            patch.object(
                sni_library, "_query_public_dns", return_value=["93.184.216.34"]
            ) as query_dns,
            patch.object(
                sni_library,
                "_tls_probe",
                return_value={
                    "tls_version": "TLSv1.3",
                    "alpn": "h2",
                    "latency_ms": 18.0,
                    "cert_expires_at": expires_at,
                },
            ),
            patch.object(sni_library, "_redirects_to_other_domain", return_value=False),
            patch.object(sni_library, "_has_ocsp_stapling", return_value=True),
            patch.object(
                sni_library, "_verify_certificate_chain", return_value=(True, None)
            ),
        ):
            result = sni_library.check_domain("fixture-sni.invalid")

        query_dns.assert_called_once()
        self.assertTrue(result["tls13_ok"])
        self.assertTrue(result["http2_ok"])
        self.assertTrue(result["reachable_from_host"])
        self.assertFalse(result["is_redirect"])
        self.assertTrue(result["chain_valid"])
        self.assertIsNone(result["error"])
        self.assertTrue(sni_library.automatic_checks_ok(result))


class SniCertificateChainTests(unittest.TestCase):
    def test_verify_return_code_zero_is_valid(self):
        completed = MagicMock(
            stdout="...\nVerify return code: 0 (ok)\n", stderr=""
        )
        with patch.object(sni_library.subprocess, "run", return_value=completed):
            valid, issue = sni_library._verify_certificate_chain(
                "fixture-sni.invalid", "203.0.113.1", 5.0
            )
        self.assertTrue(valid)
        self.assertIsNone(issue)

    def test_verify_return_code_nonzero_reports_reason(self):
        completed = MagicMock(
            stdout="...\nVerify return code: 18 (self-signed certificate)\n",
            stderr="",
        )
        with patch.object(sni_library.subprocess, "run", return_value=completed):
            valid, issue = sni_library._verify_certificate_chain(
                "fixture-sni.invalid", "203.0.113.1", 5.0
            )
        self.assertFalse(valid)
        self.assertEqual(issue, "self-signed certificate")

    def test_unparseable_output_raises(self):
        completed = MagicMock(stdout="garbled openssl output", stderr="")
        with patch.object(sni_library.subprocess, "run", return_value=completed):
            with self.assertRaises(sni_library.SniLibraryError):
                sni_library._verify_certificate_chain(
                    "fixture-sni.invalid", "203.0.113.1", 5.0
                )


class SniRecheckTests(unittest.TestCase):
    def test_recheck_does_not_overwrite_manual_cn_reachability(self):
        entry = qualified_entry(
            cn_reachable=False,
            last_checked_at=datetime.now(timezone.utc) - timedelta(days=2),
        )
        db = MagicMock()
        db.query.return_value.all.return_value = [entry]
        result = {
            "tls13_ok": True,
            "http2_ok": True,
            "is_redirect": False,
            "ocsp_stapling": True,
            "reachable_from_host": True,
            "latency_ms": 25.0,
            "cert_expires_at": datetime.now(timezone.utc) + timedelta(days=30),
            "last_checked_at": datetime.now(timezone.utc),
        }

        with (
            patch.object(sni_library, "SessionLocal", return_value=db),
            patch.object(sni_library, "check_domain", return_value=result),
        ):
            checked = sni_library.recheck_all_sni_entries()

        self.assertEqual(checked, 1)
        self.assertIs(entry.cn_reachable, False)
        db.commit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
