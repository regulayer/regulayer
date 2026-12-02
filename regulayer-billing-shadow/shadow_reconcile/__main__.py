from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from .core import ValidationFailure, canonical_json, read_events, reconcile
from .receipt import generate_test_keypair, load_private_key, load_public_key, make_receipt, verify_receipt, write_json


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="shadow_reconcile", description="Offline billing shadow-reconciliation harness")
    sub = p.add_subparsers(dest="command")
    run = sub.add_parser("run", help="reconcile a CSV against an explicit policy")
    run.add_argument("--input", type=Path, required=True)
    run.add_argument("--policy", type=Path, required=True)
    run.add_argument("--output-dir", type=Path, required=True)
    run.add_argument("--private-key", type=Path)
    run.add_argument("--strict", action="store_true")
    verify = sub.add_parser("verify-receipt", help="verify a shadow receipt")
    verify.add_argument("--report", type=Path, required=True)
    verify.add_argument("--receipt", type=Path, required=True)
    verify.add_argument("--public-key", type=Path)
    keys = sub.add_parser("generate-test-key", help="generate local-only Ed25519 PEM test keys")
    keys.add_argument("--private-key", type=Path, required=True)
    keys.add_argument("--public-key", type=Path, required=True)
    return p


def run(args: argparse.Namespace) -> int:
    try:
        policy = json.loads(args.policy.read_text(encoding="utf-8"))
        events, duplicates, errors = read_events(args.input)
        report = reconcile(events, policy, hashlib.sha256(args.input.read_bytes()).hexdigest(), duplicates, errors, strict=False)
        args.output_dir.mkdir(parents=True, exist_ok=True)
        report_path = args.output_dir / "report.json"
        receipt_path = args.output_dir / "receipt.json"
        write_json(report_path, report)
        private = load_private_key(args.private_key) if args.private_key else None
        write_json(receipt_path, make_receipt(report, private))
        print(json.dumps({"report": str(report_path), "receipt": str(receipt_path), "input_data_errors": len(errors), "indeterminate_comparisons": report["run_counts"]["indeterminate_comparisons"]}, sort_keys=True))
        if duplicates["conflicting_duplicate_ids"] or errors or (args.strict and report["run_counts"]["indeterminate_comparisons"]):
            return 2
        return 0
    except (OSError, json.JSONDecodeError, ValidationFailure, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def verify(args: argparse.Namespace) -> int:
    try:
        report = json.loads(args.report.read_text(encoding="utf-8"))
        receipt = json.loads(args.receipt.read_text(encoding="utf-8"))
        trusted = load_public_key(args.public_key) if args.public_key else None
        valid, message = verify_receipt(report, receipt, trusted)
        print(message)
        return 0 if valid else 1
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"verification error: {exc}", file=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.command == "run":
        return run(args)
    if args.command == "verify-receipt":
        return verify(args)
    if args.command == "generate-test-key":
        try:
            args.private_key.parent.mkdir(parents=True, exist_ok=True)
            args.public_key.parent.mkdir(parents=True, exist_ok=True)
            generate_test_keypair(args.private_key, args.public_key)
            print("generated local-only Ed25519 test keys")
            return 0
        except (OSError, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    parser().print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
