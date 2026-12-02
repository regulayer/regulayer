# Billing Shadow Reconciliation Harness

This is a standalone, offline analysis tool for comparing synthetic or explicitly authorized billing event exports with buyer-configured policy semantics. It does not import, connect to, or alter production billing, quota, ingestion, recorder, gateway, or proof-generation code.

Synthetic runs test software mechanics only. They do not establish buyer discrepancies, billing correctness, legal compliance, commercial validation, or the commercial hypothesis. A real shadow replay still requires real anonymized exports and buyer-confirmed policy decisions.

## Run

From this directory:

```bash
python -m shadow_reconcile run \
  --input fixtures/synthetic_events.csv \
  --policy fixtures/synthetic_policy.json \
  --output-dir /tmp/shadow-output
```

The command writes `report.json` and `receipt.json` to the selected output directory. Generated output is intentionally outside the repository in normal use. Customer and tenant identifiers are not written to reports; deterministic pseudonymous labels preserve grouping while revealing equality and should not be treated as anonymization against a party that knows the original identifiers.

Exit codes:

- `0`: report completed with no input-data errors; indeterminate comparisons are allowed in default mode.
- `1`: receipt verification failed.
- `2`: invalid input, conflicting duplicate IDs, strict-mode indeterminate comparison, policy error, or CLI error.

Strict mode returns `2` if any comparison is indeterminate, input-data error exists, or validation warning remains:

```bash
python -m shadow_reconcile run --input events.csv --policy policy.json --output-dir ./shadow-output --strict
```

## Receipts

A hash-only receipt is not authenticated. To produce an Ed25519-signed receipt, explicitly supply a local test or buyer-authorized private PEM key:

```bash
python -m shadow_reconcile generate-test-key --private-key /tmp/test-private.pem --public-key /tmp/test-public.pem
python -m shadow_reconcile run --input events.csv --policy policy.json --output-dir /tmp/shadow-output --private-key /tmp/test-private.pem
python -m shadow_reconcile verify-receipt --report /tmp/shadow-output/report.json --receipt /tmp/shadow-output/receipt.json --public-key /tmp/test-public.pem
```

The signature covers exactly the canonical report bytes: UTF-8 JSON, recursively sorted keys, `ensure_ascii=false`, and separators `(',', ':')`, with no trailing newline. Receipt fields use standard padded Base64. Verification requires an explicitly supplied trusted public key; a key embedded in the receipt is only an identity hint. This receipt format is separate from `scripts/offline_verifier.py`, which verifies Regulayer proof bundles.

## Semantics

All quantities are non-negative `Decimal` seconds; zero is valid. Offset-aware timestamps are normalized to UTC and naive timestamps are rejected. The event duration must exactly equal `window_end - window_start` using Decimal arithmetic. Exactly one non-blank `customer_id` or `tenant_id` is required. Exact retries are deduplicated only when every normalized schema field matches. Conflicting rows sharing an event ID are input-data errors and are excluded from aggregation.

Deltas use `observed - expected`. Positive billable or quota deltas mean observed usage is higher; negative values mean it is lower. A single event can have multiple classifications in this fixed order: `decision_mismatch`, `boundary_rounding_drift`, `quota_limit_drift`, `indeterminate`, `input_data_error`, or exclusive `none`.

The policy must explicitly define meter units, duration and billable rounding, quota-window type and boundary, quota usage basis, deterministic ordering, and admission semantics. Missing or ambiguous buyer-specific policy produces `indeterminate`; the harness does not guess.

## Layout

- `shadow_reconcile/`: implementation and CLI.
- `fixtures/`: clearly synthetic policy and event examples.
- `tests/`: automated tests.
- `docs/schema.md`: CSV and report schema.
- `docs/policy.md`: policy contract.
- `docs/verification.md`: receipt verification contract.
- `docs/LIMITATIONS.md`: evidence and interpretation limitations.
