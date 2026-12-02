"""Separate receipt format for shadow-reconcile reports."""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .core import canonical_json, sha256_hex

RECEIPT_SCHEMA = "billing-shadow-receipt/v1"


def load_private_key(path: Path) -> Ed25519PrivateKey:
    key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError("private key is not Ed25519")
    return key


def load_public_key(path: Path) -> Ed25519PublicKey:
    key = serialization.load_pem_public_key(path.read_bytes())
    if not isinstance(key, Ed25519PublicKey):
        raise ValueError("public key is not Ed25519")
    return key


def make_receipt(report: dict[str, Any], private_key: Ed25519PrivateKey | None = None) -> dict[str, Any]:
    report_bytes = canonical_json(report)
    report_hash = sha256_hex(report_bytes)
    receipt: dict[str, Any] = {
        "receipt_schema": RECEIPT_SCHEMA,
        "hash_algorithm": "SHA-256",
        "report_hash": report_hash,
        "signed_bytes": "canonical_report_json_utf8",
        "authentication": {"mode": "ed25519" if private_key else "hash-only", "authenticated": bool(private_key)},
    }
    if private_key:
        public_bytes = private_key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        receipt["public_key_base64"] = base64.b64encode(public_bytes).decode("ascii")
        receipt["signature_base64"] = base64.b64encode(private_key.sign(report_bytes)).decode("ascii")
    return receipt


def write_json(path: Path, value: dict[str, Any]) -> None:
    path.write_bytes(canonical_json(value) + b"\n")


def verify_receipt(report: dict[str, Any], receipt: dict[str, Any], trusted_public_key: Ed25519PublicKey | None = None) -> tuple[bool, str]:
    if receipt.get("receipt_schema") != RECEIPT_SCHEMA:
        return False, "unsupported receipt schema"
    report_bytes = canonical_json(report)
    if sha256_hex(report_bytes) != receipt.get("report_hash"):
        return False, "report hash mismatch"
    mode = receipt.get("authentication", {}).get("mode")
    if mode == "hash-only":
        if receipt.get("authentication", {}).get("authenticated") is not False:
            return False, "hash-only receipt must state authenticated=false"
        return True, "hash verified; no authentication is provided"
    if mode != "ed25519" or trusted_public_key is None:
        return False, "signed receipt requires an explicitly supplied trusted public key"
    try:
        expected_public = base64.b64decode(receipt["public_key_base64"], validate=True)
        signature = base64.b64decode(receipt["signature_base64"], validate=True)
        trusted_public_key.verify(signature, report_bytes)
        actual_public = trusted_public_key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        if actual_public != expected_public:
            return False, "receipt identity/public-key mismatch"
    except (KeyError, ValueError, InvalidSignature) as exc:
        return False, f"signature verification failed: {exc}"
    return True, "report hash and Ed25519 signature verified"


def generate_test_keypair(private_path: Path, public_path: Path) -> None:
    private = Ed25519PrivateKey.generate()
    private_path.write_bytes(private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    public_path.write_bytes(private.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    private_path.chmod(0o600)
