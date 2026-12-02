# Receipt verification

The shadow harness uses `billing-shadow-receipt/v1`; it is not compatible with the Regulayer proof-bundle verifier. A receipt contains the SHA-256 hash of the report and identifies the exact canonical report bytes that were signed.

Hash-only mode reports `authenticated: false` and provides integrity checking only. Signed mode uses Ed25519 with PEM keys and standard padded Base64. The signature is over the canonical report JSON bytes, not over the report hash string. Verification requires a trusted public PEM supplied by the verifier. The public key embedded in the receipt is only an identity hint; the verifier compares it to the explicitly supplied key.

A modified report, invalid signature, malformed Base64, or trusted-key mismatch returns a failed verification and non-zero exit code. Local test keys may be generated with `generate-test-key`; production private keys must never be generated, loaded automatically, or committed with this module.
