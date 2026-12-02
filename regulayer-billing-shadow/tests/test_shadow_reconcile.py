from __future__ import annotations

import json
from pathlib import Path

import pytest

from shadow_reconcile.core import ValidationFailure, canonical_json, read_events, reconcile, validate_policy
from shadow_reconcile.receipt import generate_test_keypair, load_private_key, load_public_key, make_receipt, verify_receipt

ROOT = Path(__file__).parents[1]
POLICY = json.loads((ROOT / "fixtures/synthetic_policy.json").read_text())


def write_csv(tmp_path, text):
    path = tmp_path / "events.csv"
    path.write_text(text, encoding="utf-8")
    return path


def test_fixture_deduplicates_and_normalizes_offsets():
    events, counts, errors = read_events(ROOT / "fixtures/synthetic_events.csv")
    assert counts["exact_duplicates"] == 1
    assert not errors
    assert len(events) == 3
    assert events[0].window_start.tzinfo is not None


def test_exact_decimal_duration_is_required(tmp_path):
    path = write_csv(tmp_path, "event_id,customer_id,tenant_id,meter_name,window_start,window_end,duration,configured_quota,observed_allowed,observed_billable_seconds,observed_quota_seconds\ne1,c,,synthetic_runtime,2026-01-01T00:00:00+00:00,2026-01-01T00:00:10.001+00:00,10.000,20,true,10,10\n")
    events, _, errors = read_events(path)
    assert not events
    assert "source_duration_inconsistency" in errors[0]["message"]


def test_naive_timestamps_are_rejected(tmp_path):
    path = write_csv(tmp_path, "event_id,customer_id,tenant_id,meter_name,window_start,window_end,duration,configured_quota,observed_allowed,observed_billable_seconds,observed_quota_seconds\ne1,c,,synthetic_runtime,2026-01-01T00:00:00,2026-01-01T00:00:01+00:00,1,20,true,1,1\n")
    events, _, errors = read_events(path)
    assert not events
    assert "explicit timezone" in errors[0]["message"]


def test_conflicting_duplicate_id_is_excluded(tmp_path):
    row = "event_id,customer_id,tenant_id,meter_name,window_start,window_end,duration,configured_quota,observed_allowed,observed_billable_seconds,observed_quota_seconds\ne1,c,,synthetic_runtime,2026-01-01T00:00:00+00:00,2026-01-01T00:00:01+00:00,1,20,true,1,1\ne1,c,,synthetic_runtime,2026-01-01T00:00:00+00:00,2026-01-01T00:00:02+00:00,2,20,true,2,2\n"
    events, counts, errors = read_events(write_csv(tmp_path, row))
    assert not events
    assert counts["conflicting_duplicate_ids"] == 1
    assert errors


def test_missing_policy_semantics_are_rejected():
    with pytest.raises(ValidationFailure):
        validate_policy({"schema_version": "1", "policy_id": "x", "meters": {"m": {"unit": "seconds"}}})


def test_report_is_deterministic():
    events, counts, errors = read_events(ROOT / "fixtures/synthetic_events.csv")
    first = reconcile(events, POLICY, "input-hash", counts, errors)
    second = reconcile(events, POLICY, "input-hash", counts, errors)
    assert canonical_json(first) == canonical_json(second)


def test_signed_receipt_and_tampering(tmp_path):
    private_path, public_path = tmp_path / "test-private.pem", tmp_path / "test-public.pem"
    generate_test_keypair(private_path, public_path)
    private = load_private_key(private_path)
    public = load_public_key(public_path)
    report = {"report_schema": "test", "value": "synthetic"}
    receipt = make_receipt(report, private)
    assert verify_receipt(report, receipt, public) == (True, "report hash and Ed25519 signature verified")
    tampered = {**report, "value": "modified"}
    assert verify_receipt(tampered, receipt, public)[0] is False
    other_private_path, other_public_path = tmp_path / "other-private.pem", tmp_path / "other-public.pem"
    generate_test_keypair(other_private_path, other_public_path)
    assert verify_receipt(report, receipt, load_public_key(other_public_path))[0] is False


def test_hash_only_receipt_is_explicitly_unauthenticated():
    report = {"report_schema": "test"}
    receipt = make_receipt(report)
    assert verify_receipt(report, receipt)[0] is True
    assert receipt["authentication"] == {"mode": "hash-only", "authenticated": False}
