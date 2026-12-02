"""Offline billing shadow reconciliation engine."""
from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_DOWN, ROUND_FLOOR, ROUND_HALF_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP, ROUND_UP
from pathlib import Path
from typing import Any

REQUIRED_COLUMNS = {
    "event_id", "meter_name", "window_start", "window_end", "duration",
    "configured_quota", "observed_allowed", "observed_billable_seconds",
    "observed_quota_seconds",
}
CLASSIFICATION_ORDER = ["decision_mismatch", "boundary_rounding_drift", "quota_limit_drift", "indeterminate", "input_data_error", "none"]


class ValidationFailure(ValueError):
    """An actionable input or policy validation failure."""


@dataclass(frozen=True)
class Event:
    event_id: str
    subject_kind: str
    subject_id: str
    meter_name: str
    window_start: datetime
    window_end: datetime
    duration: Decimal
    configured_quota: Decimal
    observed_allowed: bool
    observed_billable_seconds: Decimal
    observed_quota_seconds: Decimal
    service: str | None = None
    worker: str | None = None

    @property
    def normalized_fields(self) -> tuple[Any, ...]:
        return (
            self.event_id, self.subject_kind, self.subject_id, self.meter_name,
            self.window_start.isoformat(), self.window_end.isoformat(),
            str(self.duration), str(self.configured_quota), self.observed_allowed,
            str(self.observed_billable_seconds), str(self.observed_quota_seconds),
            self.service or "", self.worker or "",
        )


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def sha256_hex(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def pseudonymize(value: str, kind: str) -> str:
    digest = hashlib.sha256(f"shadow-reconcile:v1:{kind}:{value}".encode("utf-8")).hexdigest()[:16]
    return f"{kind}_{digest}"


def parse_timestamp(value: str, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValidationFailure(f"{field}: invalid ISO-8601 timestamp {value!r}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValidationFailure(f"{field}: timestamp must include an explicit timezone offset")
    return parsed.astimezone(timezone.utc)


def decimal(value: str, field: str) -> Decimal:
    try:
        parsed = Decimal(value.strip())
    except (InvalidOperation, AttributeError) as exc:
        raise ValidationFailure(f"{field}: invalid Decimal value {value!r}") from exc
    if not parsed.is_finite() or parsed < 0:
        raise ValidationFailure(f"{field}: value must be a finite non-negative Decimal")
    return parsed


def parse_bool(value: str, field: str) -> bool:
    normalized = value.strip().lower()
    if normalized in {"true", "1", "yes", "allowed", "allow"}:
        return True
    if normalized in {"false", "0", "no", "denied", "deny"}:
        return False
    raise ValidationFailure(f"{field}: expected true/false, got {value!r}")


def read_events(path: Path) -> tuple[list[Event], dict[str, int], list[dict[str, str]]]:
    errors: list[dict[str, str]] = []
    duplicate_counts = {"exact_duplicates": 0, "conflicting_duplicate_ids": 0}
    try:
        raw = path.read_bytes()
        text = raw.decode("utf-8-sig")
    except OSError as exc:
        raise ValidationFailure(f"input: cannot read {path}: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise ValidationFailure(f"input: CSV must be UTF-8: {exc}") from exc
    try:
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            raise ValidationFailure("input: CSV has no header row")
        missing = sorted(REQUIRED_COLUMNS - set(reader.fieldnames))
        if missing:
            raise ValidationFailure(f"input: missing required columns: {', '.join(missing)}")
        if None in reader.fieldnames:
            raise ValidationFailure("input: malformed CSV header")
        rows = list(reader)
    except csv.Error as exc:
        raise ValidationFailure(f"input: malformed CSV: {exc}") from exc

    parsed: list[Event] = []
    by_id: dict[str, Event] = {}
    conflicting_ids: set[str] = set()
    for row_number, row in enumerate(rows, start=2):
        try:
            event_id = (row.get("event_id") or "").strip()
            if not event_id:
                raise ValidationFailure("event_id: missing value")
            customer = (row.get("customer_id") or "").strip()
            tenant = (row.get("tenant_id") or "").strip()
            if bool(customer) == bool(tenant):
                raise ValidationFailure("exactly one non-blank customer_id or tenant_id is required")
            start = parse_timestamp(row["window_start"], "window_start")
            end = parse_timestamp(row["window_end"], "window_end")
            duration = decimal(row["duration"], "duration")
            if end < start:
                raise ValidationFailure("window_end must not precede window_start")
            delta = end - start
            actual_duration = (Decimal(delta.days) * Decimal(86400) + Decimal(delta.seconds) + Decimal(delta.microseconds) / Decimal(1000000))
            if actual_duration != duration:
                raise ValidationFailure(f"source_duration_inconsistency: window span is {actual_duration}, supplied duration is {duration}")
            event = Event(
                event_id=event_id,
                subject_kind="customer" if customer else "tenant",
                subject_id=customer or tenant,
                meter_name=(row.get("meter_name") or "").strip(),
                window_start=start, window_end=end, duration=duration,
                configured_quota=decimal(row["configured_quota"], "configured_quota"),
                observed_allowed=parse_bool(row["observed_allowed"], "observed_allowed"),
                observed_billable_seconds=decimal(row["observed_billable_seconds"], "observed_billable_seconds"),
                observed_quota_seconds=decimal(row["observed_quota_seconds"], "observed_quota_seconds"),
                service=(row.get("service") or "").strip() or None,
                worker=(row.get("worker") or "").strip() or None,
            )
            if not event.meter_name:
                raise ValidationFailure("meter_name: missing value")
        except (KeyError, ValidationFailure) as exc:
            message = str(exc)
            errors.append({"row": str(row_number), "event_id": (row.get("event_id") or "").strip(), "message": message})
            continue
        previous = by_id.get(event.event_id)
        if previous is not None:
            if previous.normalized_fields == event.normalized_fields:
                duplicate_counts["exact_duplicates"] += 1
            else:
                duplicate_counts["conflicting_duplicate_ids"] += 1
                conflicting_ids.add(event.event_id)
                errors.append({"row": str(row_number), "event_id": event.event_id, "message": "conflicting duplicate event_id"})
            continue
        by_id[event.event_id] = event
        parsed.append(event)
    if conflicting_ids:
        parsed = [event for event in parsed if event.event_id not in conflicting_ids]
    return parsed, duplicate_counts, errors


def _round(value: Decimal, spec: dict[str, Any]) -> Decimal:
    if not isinstance(spec, dict) or "mode" not in spec or "places" not in spec:
        raise ValidationFailure("policy: rounding requires mode and places")
    places = spec["places"]
    if not isinstance(places, int) or places < 0 or places > 18:
        raise ValidationFailure("policy: rounding places must be an integer from 0 to 18")
    quantum = Decimal(1).scaleb(-places)
    modes = {
        "half_even": ROUND_HALF_EVEN, "half_up": ROUND_HALF_UP, "half_down": ROUND_HALF_DOWN,
        "up": ROUND_UP, "down": ROUND_DOWN, "ceiling": ROUND_CEILING, "floor": ROUND_FLOOR,
    }
    if spec["mode"] not in modes:
        raise ValidationFailure(f"policy: unsupported rounding mode {spec['mode']!r}")
    return value.quantize(quantum, rounding=modes[spec["mode"]])


def validate_policy(policy: dict[str, Any]) -> None:
    required = {"schema_version", "policy_id", "meters"}
    missing = required - policy.keys()
    if missing:
        raise ValidationFailure(f"policy: missing required fields: {', '.join(sorted(missing))}")
    if not isinstance(policy["meters"], dict) or not policy["meters"]:
        raise ValidationFailure("policy: meters must be a non-empty object")
    for meter, config in policy["meters"].items():
        if not isinstance(config, dict) or not config.get("unit"):
            raise ValidationFailure(f"policy.meters.{meter}: explicit unit is required")
        for name in ("duration_rounding", "billable_rounding", "quota"):
            if name not in config:
                raise ValidationFailure(f"policy.meters.{meter}: missing {name}")
        _round(Decimal("0"), config["duration_rounding"])
        _round(Decimal("0"), config["billable_rounding"])
        quota = config["quota"]
        if not isinstance(quota, dict) or not isinstance(quota.get("window"), dict):
            raise ValidationFailure(f"policy.meters.{meter}.quota: explicit window is required")
        window = quota["window"]
        if window.get("kind") not in {"fixed_duration", "calendar_day", "calendar_month"}:
            raise ValidationFailure(f"policy.meters.{meter}.quota.window.kind: unsupported or missing")
        if window.get("boundary") not in {"start_inclusive_end_exclusive", "start_inclusive_end_inclusive"}:
            raise ValidationFailure(f"policy.meters.{meter}.quota.window.boundary: explicit supported boundary is required")
        if window["kind"] == "fixed_duration" and (not isinstance(window.get("seconds"), int) or window["seconds"] <= 0):
            raise ValidationFailure(f"policy.meters.{meter}.quota.window.seconds: positive integer required")
        if quota.get("usage_basis") not in {"duration", "billable_seconds"}:
            raise ValidationFailure(f"policy.meters.{meter}.quota.usage_basis: must be duration or billable_seconds")
        if quota.get("admission") not in {"allow_if_usage_plus_event_lte_limit", "allow_if_usage_plus_event_lt_limit"}:
            raise ValidationFailure(f"policy.meters.{meter}.quota.admission: explicit semantics are required")
        if quota.get("ordering") != "window_start_then_event_id":
            raise ValidationFailure(f"policy.meters.{meter}.quota.ordering: must be window_start_then_event_id")


def _window_key(event: Event, window: dict[str, Any]) -> str:
    start = event.window_start
    if window["kind"] == "calendar_day":
        return start.strftime("%Y-%m-%d")
    if window["kind"] == "calendar_month":
        return start.strftime("%Y-%m")
    epoch = int(start.timestamp())
    boundary = epoch - (epoch % window["seconds"])
    return str(boundary)


def reconcile(events: list[Event], policy: dict[str, Any], input_hash: str, duplicate_counts: dict[str, int], errors: list[dict[str, str]], strict: bool = False) -> dict[str, Any]:
    validate_policy(policy)
    findings: list[dict[str, Any]] = []
    aggregates: dict[tuple[str, str], dict[str, Decimal]] = {}
    indeterminate = 0
    for event in sorted(events, key=lambda e: (e.window_start, e.event_id)):
        config = policy["meters"].get(event.meter_name)
        base = {"event_id": event.event_id, "subject": pseudonymize(event.subject_id, event.subject_kind), "meter_name": event.meter_name, "service": event.service, "worker": event.worker, "classifications": [], "deltas": {}}
        if config is None:
            base["classifications"] = ["indeterminate"]
            base["indeterminate_reasons"] = ["unsupported meter name"]
            indeterminate += 1
            findings.append(base)
            continue
        duration_rounded = _round(event.duration, config["duration_rounding"])
        expected_billable = _round(duration_rounded, config["billable_rounding"])
        usage = duration_rounded if config["quota"]["usage_basis"] == "duration" else expected_billable
        # Window usage is calculated in deterministic event order below.
        base["expected"] = {"billable_seconds": str(expected_billable), "quota_seconds": str(usage)}
        base["observed"] = {"allowed": event.observed_allowed, "billable_seconds": str(event.observed_billable_seconds), "quota_seconds": str(event.observed_quota_seconds)}
        base["deltas"] = {"billable_seconds": str(event.observed_billable_seconds - expected_billable), "quota_seconds": str(event.observed_quota_seconds - usage)}
        if event.observed_billable_seconds != expected_billable:
            base["classifications"].append("boundary_rounding_drift")
        # Admission is explicit but quota usage is evaluated per subject/meter/window.
        prior_usage = Decimal("0")
        for prior in sorted(events, key=lambda e: (e.window_start, e.event_id)):
            if prior.event_id == event.event_id or prior.subject_id != event.subject_id or prior.subject_kind != event.subject_kind or prior.meter_name != event.meter_name:
                if prior.event_id == event.event_id:
                    break
                continue
            if _window_key(prior, config["quota"]["window"]) == _window_key(event, config["quota"]["window"]):
                prior_config = policy["meters"].get(prior.meter_name)
                if prior_config:
                    prior_duration = _round(prior.duration, prior_config["duration_rounding"])
                    prior_usage = prior_usage + (prior_duration if config["quota"]["usage_basis"] == "duration" else _round(prior_duration, prior_config["billable_rounding"]))
        inclusive = config["quota"]["admission"] == "allow_if_usage_plus_event_lte_limit"
        expected_allowed = (prior_usage + usage <= event.configured_quota) if inclusive else (prior_usage + usage < event.configured_quota)
        base["expected"]["allowed"] = expected_allowed
        base["expected"]["quota_window"] = _window_key(event, config["quota"]["window"])
        if expected_allowed != event.observed_allowed:
            base["classifications"].append("decision_mismatch")
        if event.observed_quota_seconds != prior_usage + usage:
            base["classifications"].append("quota_limit_drift")
        if not base["classifications"]:
            base["classifications"] = ["none"]
        base["classifications"] = sorted(set(base["classifications"]), key=CLASSIFICATION_ORDER.index)
        key = (base["subject"], event.meter_name)
        aggregate = aggregates.setdefault(key, {"event_count": Decimal("0"), "billable_delta": Decimal("0"), "quota_delta": Decimal("0")})
        aggregate["event_count"] += 1
        aggregate["billable_delta"] += event.observed_billable_seconds - expected_billable
        aggregate["quota_delta"] += event.observed_quota_seconds - usage
        findings.append(base)
    for finding in findings:
        if "indeterminate" in finding["classifications"]:
            continue
    report = {
        "report_schema": "billing-shadow-reconciliation/v1",
        "tool": {"name": "shadow-reconcile", "version": "1.0.0"},
        "policy": {"identifier": policy["policy_id"], "sha256": sha256_hex(canonical_json(policy)), "normalized": policy},
        "input_sha256": input_hash,
        "semantics": {"delta": "observed - expected", "quantity_unit": "seconds", "customer_identifiers": "deterministic pseudonymous labels"},
        "run_counts": {"input_events": len(events) + duplicate_counts["exact_duplicates"], "unique_events": len(events), "findings": len(findings), "indeterminate_comparisons": indeterminate, "input_data_errors": len(errors)},
        "duplicates": duplicate_counts,
        "input_data_errors": errors,
        "aggregates": [
            {"subject": subject, "meter_name": meter, "event_count": int(values["event_count"]), "net_billable_delta": str(values["billable_delta"]), "absolute_billable_delta": str(abs(values["billable_delta"])), "net_quota_delta": str(values["quota_delta"]), "absolute_quota_delta": str(abs(values["quota_delta"]))}
            for (subject, meter), values in sorted(aggregates.items())
        ],
        "events": findings,
        "limitations": ["Synthetic fixtures test software mechanics only.", "The harness does not establish buyer discrepancies, billing correctness, legal compliance, or commercial validation.", "Comparisons are indeterminate when buyer-specific policy is missing or ambiguous."],
    }
    if strict and (errors or indeterminate):
        raise ValidationFailure("strict mode: input-data errors or indeterminate comparisons remain")
    return report
