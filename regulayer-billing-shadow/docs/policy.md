# Policy contract

The harness never infers buyer-specific commercial behavior from a meter name. Each supported meter must declare its unit, duration rounding, billable rounding, quota window kind and boundary, quota usage basis, event ordering, and admission rule.

Supported window kinds are `fixed_duration`, `calendar_day`, and `calendar_month`. Supported boundaries are `start_inclusive_end_exclusive` and `start_inclusive_end_inclusive`. Supported quota bases are `duration` and `billable_seconds`. Supported admission rules explicitly state whether usage plus the current event must be less than or equal to, or strictly less than, the configured limit. Event ordering is currently `window_start_then_event_id`.

A policy with missing or ambiguous values is invalid for that comparison and must not produce a fabricated mismatch. The report uses `indeterminate` for unsupported or otherwise unconfigured comparisons. The policy itself is normalized into the report and hashed so the comparison context remains observable.
