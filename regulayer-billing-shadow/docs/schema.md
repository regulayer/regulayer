# Schema

## CSV input

Required columns are `event_id`, exactly one of `customer_id` or `tenant_id`, `meter_name`, `window_start`, `window_end`, `duration`, `configured_quota`, `observed_allowed`, `observed_billable_seconds`, and `observed_quota_seconds`. `service` and `worker` are optional. Quantities are non-negative Decimal seconds. Timestamps must be ISO-8601 with an explicit offset and are normalized to UTC.

The source interval must exactly equal `duration`. A mismatch is an input-data error named `source_duration_inconsistency`, not a billing drift finding. Blank identifiers are missing. Malformed CSV, missing columns, invalid values, negative values, invalid timestamps, unsupported meters, and conflicting duplicate IDs are errors.

## Report

The report is deterministic canonical JSON and contains the report/tool schema versions, normalized policy and its SHA-256, input SHA-256, semantics and sign convention, run counts, duplicate counts, pseudonymous aggregates, per-event findings, input-data errors, and limitations. Raw customer or tenant identifiers are not included.

`aggregates[].net_*_delta` uses `observed - expected`; absolute fields are non-negative magnitudes. Event classifications are ordered and `none` is exclusive.

## Canonical JSON

Canonical bytes are UTF-8 JSON with recursively sorted keys, `ensure_ascii=false`, separators `(',', ':')`, and no trailing newline. The report hash is SHA-256 over those bytes.
