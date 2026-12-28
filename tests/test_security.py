"""Tests for HMAC-SHA256 webhook verification."""

from __future__ import annotations

import unittest

from juicer.security import compute_hmac_signature, verify_hmac_signature


class TestSecurity(unittest.TestCase):
    def test_valid_hmac_signature(self) -> None:
        body = b'{"issue":{"key":"ITSD-1"},"webhookEvent":"jira:issue_created"}'
        secret = "super-secret-key"
        sig = compute_hmac_signature(body, secret)
        self.assertTrue(verify_hmac_signature(body, sig, secret))
        # Uppercase hex in header should still verify.
        self.assertTrue(verify_hmac_signature(body, sig.upper(), secret))

    def test_tampered_payload_rejected(self) -> None:
        body = b'{"issue":{"key":"ITSD-1"}}'
        sig = compute_hmac_signature(body, "secret-1")
        self.assertFalse(verify_hmac_signature(b'{"issue":{"key":"ITSD-2"}}', sig, "secret-1"))

    def test_missing_or_malformed_inputs_rejected(self) -> None:
        body = b"{}"
        sig = compute_hmac_signature(body, "secret-1")
        self.assertFalse(verify_hmac_signature(body, None, "secret-1"))
        self.assertFalse(verify_hmac_signature(body, "", "secret-1"))
        self.assertFalse(verify_hmac_signature(body, sig, ""))
        self.assertFalse(verify_hmac_signature(body, "md5=deadbeef", "secret-1"))
        self.assertFalse(verify_hmac_signature(body, "no-prefix-hex", "secret-1"))


if __name__ == "__main__":
    unittest.main()
