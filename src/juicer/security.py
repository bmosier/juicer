"""Cryptographic HMAC-SHA256 webhook signature verification."""

from __future__ import annotations

import hashlib
import hmac


def compute_hmac_signature(payload: bytes, secret: str) -> str:
    """Compute a standard `sha256=<hex>` HMAC signature over raw webhook bytes."""
    digest = hmac.new(
        secret.encode("utf-8"),
        msg=payload,
        digestmod=hashlib.sha256,
    ).hexdigest()
    return f"sha256={digest}"


def verify_hmac_signature(
    payload: bytes,
    signature_header: str | None,
    secret: str,
) -> bool:
    """Verify an inbound webhook signature using constant-time comparison.

    Supports both Atlassian (`X-Hub-Signature: sha256=<hex>`) and bare hex digests.
    Returns False if the secret or header is missing or malformed.
    """
    if not secret or not signature_header:
        return False

    header = signature_header.strip()
    expected = compute_hmac_signature(payload, secret)

    if header.lower().startswith("sha256="):
        provided = "sha256=" + header.split("=", 1)[1].strip().lower()
    else:
        return False

    return hmac.compare_digest(expected, provided)
