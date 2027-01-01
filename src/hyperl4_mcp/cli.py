from __future__ import annotations

import argparse
from collections.abc import Sequence
import json
import sys
from typing import Any, TextIO

from .client import HyperL4Client
from .models import (
    PACKAGE_NAME,
    PACKAGE_VERSION,
    HyperL4Config,
    HyperL4Error,
    InputValidationError,
)
from .server import HyperL4MCPServer


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PACKAGE_NAME,
        description="Zero-dependency MCP stdio server and client for Hyperliquid L4 microstructure.",
    )
    parser.add_argument(
        "--base-url",
        default=None,
        help="HyperL4 API base URL (default: HYPERL4_BASE_URL or https://liquidationwall.com).",
    )
    parser.add_argument(
        "--api-key",
        default=None,
        help="Optional HYPERL4_API_KEY for live real-time Hyperliquid L4 tools.",
    )
    parser.add_argument(
        "--sample-url",
        default=None,
        help="Public R2 sample manifest URL (default: HYPERL4_SAMPLE_MANIFEST_URL).",
    )
    parser.add_argument(
        "--checkout-url",
        default=None,
        help="Self-serve USDC checkout base URL (default: HYPERL4_CHECKOUT_URL or https://pay.liquidationwall.com).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        help="HTTP request timeout in seconds (default: 15.0).",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Run a smoke verification against the configured HyperL4 API and exit.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"{PACKAGE_NAME} {PACKAGE_VERSION}",
    )
    return parser


def run_check(client: HyperL4Client) -> tuple[int, dict[str, Any]]:
    report: dict[str, Any] = {
        "status": "ok",
        "package": PACKAGE_NAME,
        "version": PACKAGE_VERSION,
        "base_url": client.config.base_url,
        "auth_mode": client.config.auth_mode,
        "sample_manifest_url": client.config.sample_manifest_url,
        "checkout_base_url": client.config.checkout_base_url,
    }
    ok = True

    try:
        catalog = client.get_catalog()
        packs = catalog.get("packs") if isinstance(catalog.get("packs"), list) else []
        report["catalog"] = {
            "ok": True,
            "schema": catalog.get("schema"),
            "platform_mode": catalog.get("platform_mode"),
            "live_coins": catalog.get("live_coins"),
            "pack_count": len(packs),
            "configured_sample_manifest_url": catalog.get("configured_sample_manifest_url"),
        }
    except HyperL4Error as exc:
        ok = False
        report["catalog"] = {"ok": False, **exc.to_payload()}

    try:
        audit = client.get_audit_proof()
        formal = audit.get("formal_spec") if isinstance(audit.get("formal_spec"), dict) else {}
        rmp = audit.get("rmp_reconciliation") if isinstance(audit.get("rmp_reconciliation"), dict) else {}
        report["audit_proof"] = {
            "ok": True,
            "verification_status": formal.get("verification_status"),
            "theorem_count": formal.get("theorem_count"),
            "sorry_count": formal.get("sorry_count"),
            "custom_axioms": formal.get("custom_axioms"),
            "upstream_connected": audit.get("upstream_connected"),
            "coin_count": audit.get("coin_count"),
            "book_diff_errors": rmp.get("book_diff_errors"),
        }
    except HyperL4Error as exc:
        ok = False
        report["audit_proof"] = {"ok": False, **exc.to_payload()}

    try:
        sample = client.get_historical_sample()
        report["historical_sample"] = {
            "ok": True,
            "status": sample.get("status", "published"),
            "schema": sample.get("schema"),
            "manifest_url": sample.get("manifest_url", client.config.sample_manifest_url),
        }
    except HyperL4Error as exc:
        ok = False
        report["historical_sample"] = {"ok": False, **exc.to_payload()}

    if client.config.api_key is not None:
        try:
            markets = client.list_markets(limit=5)
            report["authenticated_markets"] = {
                "ok": True,
                "count": markets.get("count"),
                "total_count": markets.get("total_count"),
            }
        except HyperL4Error as exc:
            ok = False
            report["authenticated_markets"] = {"ok": False, **exc.to_payload()}

    if not ok:
        report["status"] = "error"
    return (0 if ok else 1), report


def main(
    argv: Sequence[str] | None = None,
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    out_stream = sys.stdout if stdout is None else stdout
    err_stream = sys.stderr if stderr is None else stderr

    try:
        config = HyperL4Config.from_env(
            base_url=args.base_url,
            api_key=args.api_key,
            sample_manifest_url=args.sample_url,
            checkout_base_url=args.checkout_url,
            timeout_s=args.timeout,
        )
    except InputValidationError as exc:
        err_stream.write(f"{PACKAGE_NAME}: invalid configuration: {exc.message}\n")
        err_stream.flush()
        return 2

    client = HyperL4Client(config)
    if args.check:
        code, report = run_check(client)
        out_stream.write(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
        out_stream.flush()
        return code

    server = HyperL4MCPServer(client)
    return server.serve_stdio(stdin=stdin, stdout=out_stream, stderr=err_stream)
