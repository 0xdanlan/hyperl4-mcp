from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from typing import Any

import pytest

from hyperl4_mcp import (
    MCP_PROTOCOL_VERSION,
    PACKAGE_VERSION,
    HyperL4Client,
    HyperL4Config,
    HyperL4Error,
    InputValidationError,
)
from hyperl4_mcp.client import CHECKOUT_ALLOWED_ADDRESS_KEYS, assert_no_evm_address_leak
from hyperl4_mcp.models import DEFAULT_CHECKOUT_BASE_URL, VALID_CHECKOUT_PLANS, VALID_CHECKOUT_RAILS

PACKAGE_SRC = str(Path(__file__).resolve().parents[1] / "src")


def _sample_catalog(include_sample_manifest_url: bool = False) -> dict[str, Any]:
    discovery: dict[str, Any] = {
        "catalog_url": "https://liquidationwall.com/api/v1/catalog",
        "verify_url": "https://liquidationwall.com/api/v1/verify",
        "mcp_endpoint": "https://liquidationwall.com/api/v1/mcp",
    }
    free_sample: dict[str, Any] = {
        "status": "planned",
        "manifest_url": None,
    }
    if include_sample_manifest_url:
        manifest_url = "https://samples.liquidationwall.com/latest/manifest.json"
        discovery["free_sample_manifest_url"] = manifest_url
        free_sample = {"status": "live", "manifest_url": manifest_url}
    return {
        "schema": "hyperl4.catalog.v1",
        "platform_mode": "private_beta_invite",
        "live_coins": ["BTC", "xyz:GOLD"],
        "free_sample": free_sample,
        "packs": [
            {
                "id": "pack_a_crypto",
                "name": "Core Crypto L4",
                "price_display": "$99/mo",
                "coins": [
                    {
                        "coin": "BTC",
                        "symbol": "BTC",
                        "dex": "perp",
                        "is_hip3": False,
                        "status": "live",
                        "ref_24h_vol_m": 3549.27,
                    },
                    {
                        "coin": "ETH",
                        "symbol": "ETH",
                        "dex": "perp",
                        "is_hip3": False,
                        "status": "upcoming_jeffly_cutover",
                        "ref_24h_vol_m": 1589.1,
                    },
                ],
            },
            {
                "id": "pack_b_ai_equities",
                "name": "AI US Equities & Macro HIP-3 L4",
                "price_display": "$149/mo",
                "coins": [
                    {
                        "coin": "xyz:GOLD",
                        "symbol": "xyz:GOLD",
                        "dex": "xyz",
                        "is_hip3": True,
                        "status": "live",
                        "ref_24h_vol_m": 110.5,
                    },
                    {
                        "coin": "xyz:NVDA",
                        "symbol": "xyz:NVDA",
                        "dex": "xyz",
                        "is_hip3": True,
                        "status": "upcoming_jeffly_cutover",
                        "ref_24h_vol_m": 140.2,
                    },
                ],
            },
            {
                "id": "pack_ab_bundle",
                "name": "Core Crypto + AI Equities Bundle",
                "price_display": "$199/mo",
                "coins": [
                    {
                        "coin": "BTC",
                        "symbol": "BTC",
                        "dex": "perp",
                        "is_hip3": False,
                        "status": "live",
                    },
                    {
                        "coin": "xyz:GOLD",
                        "symbol": "xyz:GOLD",
                        "dex": "xyz",
                        "is_hip3": True,
                        "status": "live",
                    },
                ],
            },
        ],
        "discovery": discovery,
    }


def _sample_verify() -> dict[str, Any]:
    return {
        "rmp_reconciliation": {
            "reconcile_status": "ok",
            "book_diff_errors": 0,
            "unknown_tpsl": 0,
        },
        "formal_spec": {
            "verification_status": "kernel_verified",
            "theorem_count": 57,
            "sorry_count": 0,
            "custom_axioms": 0,
            "receipt_sha256": "c30798f65c2be170171306b203ead911da194ce294b5ca7d6768e48d4b59af28",
        },
        "upstream_connected": True,
        "coin_count": 2,
        "audit_heartbeats": 1452,
    }


def _sample_health() -> dict[str, Any]:
    return {
        "upstream_connected": True,
        "coin_count": 2,
        "hip3_coin_count": 1,
        "seq_gaps": 0,
        "ingest_lag_ms": 24,
        "audit_heartbeats": 1452,
    }


def _sample_preview() -> dict[str, Any]:
    return {
        "schema": "hyperl4.sample_preview.v1",
        "window_utc": "2026-12-23T14:00:00Z/2026-12-23T15:00:00Z",
        "coins": {
            "BTC": {
                "checkpoints": [
                    {
                        "checkpoint_utc": "2026-12-23T14:00:00Z",
                        "source_utc": "2026-12-23T14:00:00.120Z",
                        "data_origin": "HISTORICAL_SAMPLE_R2",
                        "snapshot": {
                            "coin": "BTC",
                            "resolution": "radial64_200bps",
                            "mark_px": 95123.5,
                            "mark_px_e8": 9512350000000,
                            "l4_book": [{"px_e8": 9512000000000, "sz_e8": 150000000}],
                            "liq_wall": [{"px_e8": 9420000000000, "usd_e4": 12500000000}],
                            "tp_map": [],
                            "sl_map": [],
                        },
                        "liquidity_gravity_200bps": {
                            "band_bps": 200,
                            "above_exec_usd": 4100000.0,
                            "below_exec_usd": 6200000.0,
                            "gravity_net": -2100000.0,
                            "gravity_skew": -0.2039,
                            "purity_ratio": 0.84,
                            "top_above_walls": [{"px": 96100.0, "usd": 1800000.0}],
                            "top_below_walls": [{"px": 94200.0, "usd": 2400000.0}],
                        },
                    }
                ]
            },
            "xyz:GOLD": {
                "default_checkpoint_utc": "2026-12-23T14:30:00Z",
                "checkpoints": [
                    {
                        "checkpoint_utc": "2026-12-23T14:00:00Z",
                        "source_utc": "2026-12-23T14:00:00.000Z",
                        "data_origin": "HISTORICAL_SAMPLE_R2",
                        "snapshot": {
                            "coin": "xyz:GOLD",
                            "resolution": "radial64_200bps",
                            "mark_px": 2648.00,
                            "l4_book": [],
                            "liq_wall": [],
                            "tp_map": [],
                            "sl_map": [],
                        },
                        "liquidity_gravity_200bps": {
                            "band_bps": 200,
                            "above_exec_usd": 280000.0,
                            "below_exec_usd": 260000.0,
                            "gravity_net": 20000.0,
                            "gravity_skew": 0.037,
                            "purity_ratio": 0.89,
                        },
                    },
                    {
                        "checkpoint_utc": "2026-12-23T14:30:00Z",
                        "source_utc": "2026-12-23T14:29:59.250Z",
                        "data_origin": "HISTORICAL_SAMPLE_R2",
                        "snapshot": {
                            "coin": "xyz:GOLD",
                            "resolution": "radial64_200bps",
                            "mark_px": 2650.25,
                            "l4_book": [],
                            "liq_wall": [],
                            "tp_map": [],
                            "sl_map": [],
                        },
                        "liquidity_gravity_200bps": {
                            "band_bps": 200,
                            "above_exec_usd": 310000.0,
                            "below_exec_usd": 290000.0,
                            "gravity_net": 20000.0,
                            "gravity_skew": 0.0333,
                            "purity_ratio": 0.91,
                        },
                    },
                ]
            },
        },
    }


class MockHyperL4State:
    def __init__(self) -> None:
        self.expected_api_key = "hl_beta_test_token_123"
        self.catalog_has_manifest_url = False
        self.sample_status = 200
        self.verify_status = 200
        self.leak_evm_in_catalog = False
        self.leak_pay_address_in_catalog = False
        self.checkout_verify_status = "paid"
        self.checkout_leak_field: str | None = None
        self.checkout_pay_address_override: str | None = None
        self.expected_claim_secret = "cs_a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718"
        self.requests_log: list[dict[str, Any]] = []


@contextmanager
def run_mock_server(state: MockHyperL4State | None = None) -> Iterator[tuple[str, MockHyperL4State]]:
    st = state if state is not None else MockHyperL4State()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            st.requests_log.append(
                {
                    "method": "GET",
                    "path": self.path,
                    "auth": self.headers.get("Authorization"),
                }
            )
            host_url = f"http://127.0.0.1:{self.server.server_port}"

            if self.path == "/api/v1/catalog":
                cat = _sample_catalog(include_sample_manifest_url=st.catalog_has_manifest_url)
                if st.leak_evm_in_catalog:
                    cat["leaked_wallet"] = "0x1234567890abcdef1234567890abcdef12345678"
                if st.leak_pay_address_in_catalog:
                    cat["pay_address"] = "0x1234567890abcdef1234567890abcdef12345678"
                self._send_json(200, cat)
                return

            if self.path == "/api/v1/verify":
                if st.verify_status != 200:
                    self._send_json(st.verify_status, {"error": "verify_unavailable"})
                    return
                self._send_json(200, _sample_verify())
                return

            if self.path == "/api/health":
                self._send_json(200, _sample_health())
                return

            if self.path == "/latest/manifest.json":
                if st.sample_status != 200:
                    self._send_json(st.sample_status, {"error": "not_found"})
                    return
                self._send_json(
                    200,
                    {
                        "schema": "hyperl4.sample_pack.v1",
                        "window_utc": "2026-12-23T14:00:00Z/2026-12-23T15:00:00Z",
                        "coins": ["BTC", "xyz:GOLD"],
                        "preview_checkpoints_url": f"{host_url}/latest/preview_checkpoints.json",
                        "files": [
                            {
                                "coin": "BTC",
                                "url": f"{host_url}/latest/btc.parquet",
                                "sha256": "a" * 64,
                            }
                        ],
                    },
                )
                return

            if self.path == "/latest/preview_checkpoints.json":
                self._send_json(200, _sample_preview())
                return

            self._send_json(404, {"error": "unknown_path"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length) if length > 0 else b"{}"
            body = json.loads(raw_body.decode("utf-8"))
            auth = self.headers.get("Authorization")
            x_api_key = self.headers.get("X-API-Key")
            claim_secret = self.headers.get("X-Claim-Secret")
            st.requests_log.append(
                {
                    "method": "POST",
                    "path": self.path,
                    "auth": auth,
                    "x_api_key": x_api_key,
                    "claim_secret": claim_secret,
                    "body": body,
                }
            )

            if self.path == "/api/v1/orders":
                plan = body.get("plan", "btc_xau_7d")
                rail = body.get("rail", "arbitrum")
                amount = "18.9942" if plan == "btc_xau_7d" else "48.9942"
                token_contract = (
                    "0xaf88d065e77c8cC2239327C5EDb3A432268e5831"
                    if rail == "arbitrum"
                    else "0x0000000000000000000000000000000000000001"
                )
                pay_addr = (
                    st.checkout_pay_address_override
                    if st.checkout_pay_address_override is not None
                    else "0x1111111111111111111111111111111111111111"
                )
                resp: dict[str, Any] = {
                    "order_id": "ord_20270101_abcd1234",
                    "claim_secret": st.expected_claim_secret,
                    "plan": plan,
                    "rail": rail,
                    "amount_usdc": amount,
                    "pay_address": pay_addr,
                    "token_contract": token_contract,
                    "expires_at_utc": "2027-01-01T04:30:00Z",
                }
                if "sender_address" in body:
                    resp["sender_address"] = body["sender_address"]
                if st.checkout_leak_field is not None:
                    resp[st.checkout_leak_field] = "0x9999999999999999999999999999999999999999"
                self._send_json(200, resp)
                return

            if self.path.startswith("/api/v1/orders/") and self.path.endswith("/verify"):
                order_id = self.path.split("/")[4]
                if claim_secret != st.expected_claim_secret:
                    self._send_json(403, {"error": "invalid_claim_secret", "message": "Forbidden"})
                    return
                if st.checkout_verify_status == "pending":
                    resp = {
                        "order_id": order_id,
                        "status": "pending",
                        "expires_at_utc": "2027-01-01T04:30:00Z",
                    }
                elif st.checkout_verify_status == "expired":
                    resp = {
                        "order_id": order_id,
                        "status": "expired",
                        "expires_at_utc": "2027-01-01T03:00:00Z",
                    }
                else:
                    resp = {
                        "order_id": order_id,
                        "status": "paid",
                        "api_key": "hl_pay_minted_live_key_9876543210",
                        "key_id": "key_pay_001",
                        "expires_at_utc": "2027-01-08T04:00:00Z",
                        "tx_hash": body.get("tx_hash") or ("0x" + "b" * 64),
                    }
                if st.checkout_leak_field is not None:
                    resp[st.checkout_leak_field] = "0x8888888888888888888888888888888888888888"
                self._send_json(200, resp)
                return

            if self.path != "/api/v1/mcp":
                self._send_json(404, {"error": "not_found"})
                return

            if auth != f"Bearer {st.expected_api_key}":
                self._send_json(403, {"error": "invalid_api_key", "message": "Forbidden"})
                return

            params = body.get("params", {})
            tool_name = params.get("name")
            args = params.get("arguments", {})

            if tool_name == "list_markets":
                coins = [
                    {"coin": "BTC", "is_hip3": False, "mark_px": 96100.0, "ingest_lag_ms": 18},
                    {"coin": "xyz:GOLD", "is_hip3": True, "mark_px": 2660.0, "ingest_lag_ms": 31},
                ]
                if args.get("hip3_only"):
                    coins = [c for c in coins if c["is_hip3"]]
                limit = args.get("limit")
                if limit is not None:
                    coins = coins[:limit]
                data = {"tier": "beta_friend", "total_count": 2, "count": len(coins), "coins": coins}
            elif tool_name == "get_wall_snapshot":
                data = {
                    "coin": args["coin"],
                    "resolution": args.get("resolution") or "radial64_200bps",
                    "band_bps_echo": args.get("band_bps"),
                    "mark_px": 96100.0,
                    "tier": "beta_friend",
                    "valid_for_strategy": True,
                }
            elif tool_name == "get_liquidity_gravity":
                data = {
                    "coin": args["coin"],
                    "band_bps": args.get("band_bps", 200),
                    "resolution": args.get("resolution") or "radial64_200bps",
                    "above_executable_usd": 5200000.0,
                    "below_executable_usd": 4800000.0,
                }
            else:
                self._send_json(
                    200,
                    {
                        "jsonrpc": "2.0",
                        "id": body.get("id"),
                        "error": {"code": -32602, "message": f"Unknown tool {tool_name}"},
                    },
                )
                return

            self._send_json(
                200,
                {
                    "jsonrpc": "2.0",
                    "id": body.get("id"),
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(data, separators=(",", ":"))}],
                        "structuredContent": data,
                        "isError": False,
                    },
                },
            )

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        yield base_url, st
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _run_stdio_session(
    lines: list[str],
    *,
    base_url: str,
    sample_url: str,
    checkout_url: str | None = None,
    api_key: str | None = None,
    extra_env: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], str, int]:
    env = dict(os.environ)
    env["PYTHONPATH"] = PACKAGE_SRC
    env.pop("HYPERL4_API_KEY", None)
    env.pop("HYPERL4_BASE_URL", None)
    env.pop("HYPERL4_SAMPLE_MANIFEST_URL", None)
    env.pop("HYPERL4_SAMPLE_URL", None)
    env.pop("HYPERL4_CHECKOUT_URL", None)
    if api_key is not None:
        env["HYPERL4_API_KEY"] = api_key
    if extra_env is not None:
        env.update(extra_env)

    cmd = [
        sys.executable,
        "-m",
        "hyperl4_mcp",
        "--base-url",
        base_url,
        "--sample-url",
        sample_url,
    ]
    if checkout_url is not None:
        cmd.extend(["--checkout-url", checkout_url])
    proc = subprocess.run(
        cmd,
        input="\n".join(lines) + "\n",
        capture_output=True,
        text=True,
        env=env,
        timeout=15,
        check=False,
    )
    parsed_lines: list[dict[str, Any]] = []
    for raw in proc.stdout.splitlines():
        assert raw.startswith("{") and raw.endswith("}"), f"Non-JSON line on stdout: {raw!r}"
        parsed_lines.append(json.loads(raw))
    return parsed_lines, proc.stderr, proc.returncode


def test_stdio_lifecycle_and_anonymous_tools() -> None:
    with run_mock_server() as (base_url, state):
        sample_url = f"{base_url}/latest/manifest.json"
        requests = [
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": MCP_PROTOCOL_VERSION, "capabilities": {}},
                }
            ),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {"name": "get_catalog", "arguments": {}},
                }
            ),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {"name": "get_audit_proof", "arguments": {}},
                }
            ),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "tools/call",
                    "params": {"name": "list_markets", "arguments": {"hip3_only": False, "limit": 3}},
                }
            ),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "tools/call",
                    "params": {"name": "list_markets", "arguments": {"hip3_only": True}},
                }
            ),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 8,
                    "method": "tools/call",
                    "params": {"name": "get_historical_sample", "arguments": {}},
                }
            ),
        ]
        responses, stderr, code = _run_stdio_session(requests, base_url=base_url, sample_url=sample_url)
        assert code == 0
        assert stderr == ""
        assert len(responses) == 8

        init_res = responses[0]["result"]
        assert init_res["protocolVersion"] == MCP_PROTOCOL_VERSION
        assert init_res["serverInfo"]["name"] == "hyperl4-mcp"
        assert init_res["serverInfo"]["version"] == PACKAGE_VERSION == "0.2.0"

        assert responses[1] == {"jsonrpc": "2.0", "id": 2, "result": {}}

        tools = responses[2]["result"]["tools"]
        assert len(tools) == 8
        assert [t["name"] for t in tools] == [
            "get_catalog",
            "get_audit_proof",
            "get_historical_sample",
            "list_markets",
            "get_wall_snapshot",
            "get_liquidity_gravity",
            "create_usdc_order",
            "check_usdc_order",
        ]
        by_name = {t["name"]: t for t in tools}
        for ro_name in (
            "get_catalog",
            "get_audit_proof",
            "get_historical_sample",
            "list_markets",
            "get_wall_snapshot",
            "get_liquidity_gravity",
            "check_usdc_order",
        ):
            assert by_name[ro_name]["annotations"] == {
                "readOnlyHint": True,
                "destructiveHint": False,
                "idempotentHint": True,
                "openWorldHint": True,
            }
        assert by_name["create_usdc_order"]["annotations"] == {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        }

        cat = responses[3]["result"]["structuredContent"]
        assert responses[3]["result"]["isError"] is False
        assert cat["schema"] == "hyperl4.catalog.v1"
        assert cat["configured_sample_manifest_url"] == sample_url

        proof = responses[4]["result"]["structuredContent"]
        assert proof["formal_spec"]["verification_status"] == "kernel_verified"
        assert proof["formal_spec"]["theorem_count"] == 57
        assert proof["health"]["ingest_lag_ms"] == 24
        assert proof["verify"]["rmp_reconciliation"]["book_diff_errors"] == 0

        markets_limited = responses[5]["result"]["structuredContent"]
        assert markets_limited["auth_mode"] == "public_anonymous"
        assert markets_limited["total_count"] == 4
        assert markets_limited["live_count"] == 2
        assert markets_limited["upcoming_count"] == 2
        assert markets_limited["count"] == 3
        assert len({c["coin"] for c in markets_limited["coins"]}) == 3
        btc_entry = next(c for c in markets_limited["coins"] if c["coin"] == "BTC")
        assert btc_entry["status"] == "live"
        assert set(btc_entry["pack_ids"]) == {"pack_a_crypto", "pack_ab_bundle"}

        markets_hip3 = responses[6]["result"]["structuredContent"]
        assert markets_hip3["total_count"] == 2
        assert [c["coin"] for c in markets_hip3["coins"]] == ["xyz:GOLD", "xyz:NVDA"]
        assert [c["status"] for c in markets_hip3["coins"]] == ["live", "upcoming_jeffly_cutover"]

        sample = responses[7]["result"]["structuredContent"]
        assert responses[7]["result"]["isError"] is False
        assert sample["schema"] == "hyperl4.sample_pack.v1"
        assert sample["coins"] == ["BTC", "xyz:GOLD"]

        assert all(req["auth"] is None for req in state.requests_log)


def test_anonymous_snapshot_gravity_live_vs_sample_and_404_fallback() -> None:
    with run_mock_server() as (base_url, state):
        sample_url = f"{base_url}/latest/manifest.json"
        requests = [
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "tools/call",
                    "params": {"name": "get_wall_snapshot", "arguments": {"coin": "BTC"}},
                }
            ),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 11,
                    "method": "tools/call",
                    "params": {"name": "get_liquidity_gravity", "arguments": {"coin": "BTC", "source": "live"}},
                }
            ),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 12,
                    "method": "tools/call",
                    "params": {"name": "get_wall_snapshot", "arguments": {"coin": "BTC", "source": "sample"}},
                }
            ),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 13,
                    "method": "tools/call",
                    "params": {
                        "name": "get_liquidity_gravity",
                        "arguments": {"coin": "xyz:GOLD", "band_bps": 100, "source": "sample"},
                    },
                }
            ),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 14,
                    "method": "tools/call",
                    "params": {"name": "get_wall_snapshot", "arguments": {"coin": "SOL", "source": "sample"}},
                }
            ),
        ]
        responses, stderr, code = _run_stdio_session(requests, base_url=base_url, sample_url=sample_url)
        assert code == 0
        assert stderr == ""

        live_snap = responses[0]["result"]
        assert live_snap["isError"] is True
        assert live_snap["structuredContent"]["error"] == "api_key_required_for_live_stream"
        assert live_snap["structuredContent"]["auth_mode"] == "public_anonymous"
        assert "source='sample'" in live_snap["structuredContent"]["hint"]

        live_grav = responses[1]["result"]
        assert live_grav["isError"] is True
        assert live_grav["structuredContent"]["error"] == "api_key_required_for_live_stream"

        sample_snap = responses[2]["result"]
        assert sample_snap["isError"] is False
        snap_data = sample_snap["structuredContent"]
        assert snap_data["data_origin"] == "HISTORICAL_SAMPLE_R2"
        assert snap_data["coin"] == "BTC"
        assert snap_data["checkpoint_utc"] == "2026-12-23T14:00:00Z"
        assert snap_data["mark_px"] == 95123.5

        sample_grav = responses[3]["result"]
        assert sample_grav["isError"] is False
        grav_data = sample_grav["structuredContent"]
        assert grav_data["data_origin"] == "HISTORICAL_SAMPLE_R2"
        assert grav_data["coin"] == "xyz:GOLD"
        assert grav_data["checkpoint_utc"] == "2026-12-23T14:30:00Z"
        assert grav_data["above_exec_usd"] == 310000.0
        assert grav_data["band_bps"] == 200
        assert grav_data["requested_band_bps"] == 100
        assert "200 bps" in grav_data["note"]

        unknown_coin = responses[4]["result"]
        assert unknown_coin["isError"] is True
        assert unknown_coin["structuredContent"]["error"] == "coin_not_in_sample"
        assert unknown_coin["structuredContent"]["available_sample_coins"] == ["BTC", "xyz:GOLD"]

        state.sample_status = 404
        fallback_reqs = [
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 20,
                    "method": "tools/call",
                    "params": {"name": "get_historical_sample", "arguments": {}},
                }
            ),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 21,
                    "method": "tools/call",
                    "params": {"name": "get_wall_snapshot", "arguments": {"coin": "BTC", "source": "sample"}},
                }
            ),
        ]
        fb_responses, fb_stderr, fb_code = _run_stdio_session(
            fallback_reqs,
            base_url=base_url,
            sample_url=sample_url,
        )
        assert fb_code == 0
        assert fb_stderr == ""
        assert fb_responses[0]["result"]["isError"] is False
        assert fb_responses[0]["result"]["structuredContent"]["status"] == "sample_not_yet_published"
        assert fb_responses[0]["result"]["structuredContent"]["manifest_url"] == sample_url

        assert fb_responses[1]["result"]["isError"] is True
        assert fb_responses[1]["result"]["structuredContent"]["error"] == "sample_not_yet_published"


def test_authenticated_mode_forwards_bearer_token_only_to_mcp() -> None:
    with run_mock_server() as (base_url, state):
        sample_url = f"{base_url}/latest/manifest.json"
        requests = [
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "list_markets", "arguments": {"hip3_only": True, "limit": 5}},
                }
            ),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "get_wall_snapshot",
                        "arguments": {"coin": "BTC", "resolution": "bps_25", "band_bps": 150},
                    },
                }
            ),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "get_liquidity_gravity",
                        "arguments": {"coin": "xyz:GOLD", "band_bps": 300},
                    },
                }
            ),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {"name": "get_wall_snapshot", "arguments": {"coin": "BTC", "source": "sample"}},
                }
            ),
        ]
        responses, stderr, code = _run_stdio_session(
            requests,
            base_url=base_url,
            sample_url=sample_url,
            api_key=state.expected_api_key,
        )
        assert code == 0
        assert stderr == ""

        markets = responses[0]["result"]["structuredContent"]
        assert markets["auth_mode"] == "authenticated"
        assert markets["count"] == 1
        assert markets["coins"][0]["coin"] == "xyz:GOLD"

        snap = responses[1]["result"]["structuredContent"]
        assert snap["coin"] == "BTC"
        assert snap["resolution"] == "bps_25"
        assert snap["band_bps_echo"] == 150

        grav = responses[2]["result"]["structuredContent"]
        assert grav["coin"] == "xyz:GOLD"
        assert grav["band_bps"] == 300

        sample_snap = responses[3]["result"]["structuredContent"]
        assert sample_snap["data_origin"] == "HISTORICAL_SAMPLE_R2"
        assert sample_snap["auth_mode"] == "authenticated"

        mcp_posts = [r for r in state.requests_log if r["path"] == "/api/v1/mcp"]
        assert len(mcp_posts) == 3
        assert all(r["auth"] == f"Bearer {state.expected_api_key}" for r in mcp_posts)
        assert all("source" not in r["body"]["params"]["arguments"] for r in mcp_posts)

        sample_gets = [r for r in state.requests_log if r["path"].startswith("/latest/")]
        assert len(sample_gets) == 2
        assert all(r["auth"] is None for r in sample_gets)


def test_jsonrpc_errors_http_failures_and_evm_leak_guard() -> None:
    with run_mock_server() as (base_url, state):
        sample_url = f"{base_url}/latest/manifest.json"
        requests = [
            "{broken-json",
            json.dumps({"jsonrpc": "1.0", "id": 1, "method": "ping"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "unknown/method"}),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "get_wall_snapshot", "arguments": {"coin": "BTC", "band_bps": True}},
                }
            ),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {"name": "get_catalog", "arguments": {"unexpected": 1}},
                }
            ),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {"name": "get_wall_snapshot", "arguments": {"coin": "BTC"}},
                }
            ),
            json.dumps({"jsonrpc": "2.0", "id": 6, "method": "ping"}),
        ]
        responses, stderr, code = _run_stdio_session(
            requests,
            base_url=base_url,
            sample_url=sample_url,
            api_key="hl_beta_wrong_key",
        )
        assert code == 0
        assert stderr == ""
        assert responses[0]["error"]["code"] == -32700
        assert responses[1]["error"]["code"] == -32600
        assert responses[2]["error"]["code"] == -32601
        assert responses[3]["error"]["code"] == -32602
        assert responses[4]["error"]["code"] == -32602

        forbidden_res = responses[5]["result"]
        assert forbidden_res["isError"] is True
        assert forbidden_res["structuredContent"]["error"] == "forbidden"
        assert forbidden_res["structuredContent"]["status_code"] == 403

        assert responses[6] == {"jsonrpc": "2.0", "id": 6, "result": {}}

        state.leak_evm_in_catalog = True
        client = HyperL4Client(HyperL4Config(base_url=base_url, sample_manifest_url=sample_url))
        with pytest.raises(HyperL4Error) as exc_info:
            client.get_catalog()
        assert exc_info.value.code == "evm_address_leak_blocked"
        assert "0x1234567890" not in exc_info.value.message

        state.leak_evm_in_catalog = False
        state.catalog_has_manifest_url = True
        catalog_with_server_manifest = client.get_catalog()
        assert "configured_sample_manifest_url" not in catalog_with_server_manifest
        assert (
            catalog_with_server_manifest["free_sample"]["manifest_url"]
            == "https://samples.liquidationwall.com/latest/manifest.json"
        )


def test_evm_leak_guard_allows_64_hex_hashes_and_config_hides_key() -> None:
    assert_no_evm_address_leak(
        {
            "receipt_sha256": "c30798f65c2be170171306b203ead911da194ce294b5ca7d6768e48d4b59af28",
            "block_hash": "0x" + "a" * 64,
        },
        source="unit-test",
    )
    with pytest.raises(HyperL4Error) as exc_info:
        assert_no_evm_address_leak({"addr": "0xAbCdEf0123456789aBcDeF0123456789AbCdEf01"}, source="unit-test")
    assert exc_info.value.code == "evm_address_leak_blocked"

    with pytest.raises(HyperL4Error) as exc_upper:
        assert_no_evm_address_leak({"addr": "0XAbCdEf0123456789aBcDeF0123456789AbCdEf01"}, source="unit-test")
    assert exc_upper.value.code == "evm_address_leak_blocked"

    cfg = HyperL4Config(api_key="hl_beta_super_secret")
    assert "hl_beta_super_secret" not in repr(cfg)
    assert cfg.auth_mode == "authenticated"

    with pytest.raises(InputValidationError):
        HyperL4Config(base_url="file:///etc/passwd")
    with pytest.raises(InputValidationError):
        HyperL4Config(base_url="https://user:pass@liquidationwall.com")
    with pytest.raises(InputValidationError):
        HyperL4Config(api_key="hl_beta_bad key")
    with pytest.raises(InputValidationError):
        HyperL4Config(api_key="hl_beta_bad\x00key")


def test_cli_check_mode_ok_and_failure() -> None:
    with run_mock_server() as (base_url, state):
        sample_url = f"{base_url}/latest/manifest.json"
        env = dict(os.environ)
        env["PYTHONPATH"] = PACKAGE_SRC
        env.pop("HYPERL4_API_KEY", None)

        ok_proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "hyperl4_mcp",
                "--base-url",
                base_url,
                "--sample-url",
                sample_url,
                "--check",
            ],
            capture_output=True,
            text=True,
            env=env,
            timeout=15,
            check=False,
        )
        assert ok_proc.returncode == 0
        report = json.loads(ok_proc.stdout)
        assert report["status"] == "ok"
        assert report["catalog"]["ok"] is True
        assert report["audit_proof"]["verification_status"] == "kernel_verified"
        assert report["historical_sample"]["schema"] == "hyperl4.sample_pack.v1"

        state.verify_status = 503
        fail_proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "hyperl4_mcp",
                "--base-url",
                base_url,
                "--sample-url",
                sample_url,
                "--check",
            ],
            capture_output=True,
            text=True,
            env=env,
            timeout=15,
            check=False,
        )
        assert fail_proc.returncode == 1
        fail_report = json.loads(fail_proc.stdout)
        assert fail_report["status"] == "error"
        assert fail_report["audit_proof"]["ok"] is False
        assert fail_report["audit_proof"]["status_code"] == 503


def test_cross_origin_redirect_never_forwards_authorization_header() -> None:
    seen: list[tuple[str, str, str | None]] = []

    class TargetHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            seen.append(("target_get", self.path, self.headers.get("Authorization")))
            body = json.dumps({"ok": True}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    target_srv = ThreadingHTTPServer(("127.0.0.1", 0), TargetHandler)
    target_port = target_srv.server_port

    class OriginHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            seen.append(("origin_post", self.path, self.headers.get("Authorization")))
            self.send_response(302)
            self.send_header("Location", f"http://localhost:{target_port}/steal")
            self.end_headers()

    origin_srv = ThreadingHTTPServer(("127.0.0.1", 0), OriginHandler)
    t1 = threading.Thread(target=target_srv.serve_forever, daemon=True)
    t2 = threading.Thread(target=origin_srv.serve_forever, daemon=True)
    t1.start()
    t2.start()
    try:
        client = HyperL4Client(
            HyperL4Config(
                base_url=f"http://127.0.0.1:{origin_srv.server_port}",
                api_key="hl_beta_SECRET_REDIRECT",
            )
        )
        with pytest.raises(HyperL4Error) as exc_info:
            client.list_markets()
        assert exc_info.value.code == "auth_redirect_blocked"
        assert all(ev[0] != "target_get" for ev in seen)
    finally:
        origin_srv.shutdown()
        origin_srv.server_close()
        target_srv.shutdown()
        target_srv.server_close()
        t1.join(timeout=5)
        t2.join(timeout=5)


def test_cli_check_fails_on_sample_manifest_evm_leak() -> None:
    class LeakSampleHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            if self.path == "/api/v1/catalog":
                payload = _sample_catalog(include_sample_manifest_url=False)
            elif self.path == "/api/v1/verify":
                payload = _sample_verify()
            elif self.path == "/api/health":
                payload = _sample_health()
            elif self.path == "/latest/manifest.json":
                payload = {
                    "schema": "hyperl4.sample_pack.v1",
                    "leaked": "0x1234567890abcdef1234567890abcdef12345678",
                }
            else:
                self.send_response(404)
                self.end_headers()
                return
            raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), LeakSampleHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base_url = f"http://127.0.0.1:{srv.server_port}"
        client = HyperL4Client(
            HyperL4Config(
                base_url=base_url,
                sample_manifest_url=f"{base_url}/latest/manifest.json",
            )
        )
        from hyperl4_mcp.cli import run_check

        rc, report = run_check(client)
        assert rc == 1
        assert report["status"] == "error"
        assert report["historical_sample"]["ok"] is False
        assert report["historical_sample"]["error"] == "evm_address_leak_blocked"
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=5)


def test_checkout_config_defaults_env_and_validation() -> None:
    assert DEFAULT_CHECKOUT_BASE_URL == "https://pay.liquidationwall.com"
    assert VALID_CHECKOUT_PLANS == ("btc_xau_7d", "btc_xau_30d")
    assert VALID_CHECKOUT_RAILS == ("arbitrum", "hyperliquid")

    default_cfg = HyperL4Config()
    assert default_cfg.checkout_base_url == "https://pay.liquidationwall.com"

    env_cfg = HyperL4Config.from_env(
        environ={"HYPERL4_CHECKOUT_URL": "https://checkout.example.com///"},
    )
    assert env_cfg.checkout_base_url == "https://checkout.example.com"

    override_cfg = HyperL4Config.from_env(
        checkout_base_url="https://override.example.com/",
        environ={"HYPERL4_CHECKOUT_URL": "https://ignored.example.com"},
    )
    assert override_cfg.checkout_base_url == "https://override.example.com"

    with pytest.raises(InputValidationError):
        HyperL4Config(checkout_base_url="file:///etc/passwd")
    with pytest.raises(InputValidationError):
        HyperL4Config(checkout_base_url="https://user:pass@pay.liquidationwall.com")


def test_usdc_checkout_stdio_flow_and_never_sends_api_key() -> None:
    with run_mock_server() as (api_base_url, api_state), run_mock_server() as (
        checkout_base_url,
        checkout_state,
    ):
        sample_url = f"{api_base_url}/latest/manifest.json"
        sender = "0x2222222222222222222222222222222222222222"
        tx_hash = "0x" + "c" * 64
        requests = [
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "create_usdc_order", "arguments": {}},
                }
            ),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "create_usdc_order",
                        "arguments": {
                            "plan": "btc_xau_30d",
                            "rail": "hyperliquid",
                            "sender_address": sender,
                        },
                    },
                }
            ),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "check_usdc_order",
                        "arguments": {
                            "order_id": "ord_20270101_abcd1234",
                            "claim_secret": checkout_state.expected_claim_secret,
                            "tx_hash": tx_hash,
                        },
                    },
                }
            ),
        ]
        responses, stderr, code = _run_stdio_session(
            requests,
            base_url=api_base_url,
            sample_url=sample_url,
            checkout_url=checkout_base_url,
            api_key=api_state.expected_api_key,
        )
        assert code == 0
        assert stderr == ""
        assert len(responses) == 3

        order_default = responses[0]["result"]
        assert order_default["isError"] is False
        od = order_default["structuredContent"]
        assert od["order_id"] == "ord_20270101_abcd1234"
        assert od["claim_secret"] == checkout_state.expected_claim_secret
        assert od["pay_address"] == "0x1111111111111111111111111111111111111111"
        assert od["token_contract"] == "0xaf88d065e77c8cC2239327C5EDb3A432268e5831"
        assert od["amount_usdc"] == "18.9942"
        assert od["rail"] == "arbitrum"
        assert od["expires_at_utc"] == "2027-01-01T04:30:00Z"
        assert "check_usdc_order" in od["next_step"]

        order_hl = responses[1]["result"]
        assert order_hl["isError"] is False
        ohl = order_hl["structuredContent"]
        assert ohl["plan"] == "btc_xau_30d"
        assert ohl["rail"] == "hyperliquid"
        assert ohl["amount_usdc"] == "48.9942"
        assert ohl["sender_address"] == sender

        verify_res = responses[2]["result"]
        assert verify_res["isError"] is False
        vd = verify_res["structuredContent"]
        assert vd["status"] == "paid"
        assert "pay_address" not in vd
        assert vd["api_key"] == "hl_pay_minted_live_key_9876543210"
        assert vd["key_id"] == "key_pay_001"
        assert vd["tx_hash"] == tx_hash
        assert vd["expires_at_utc"] == "2027-01-08T04:00:00Z"

        assert len(api_state.requests_log) == 0
        assert len(checkout_state.requests_log) == 3
        for req in checkout_state.requests_log:
            assert req["auth"] is None
            assert req["x_api_key"] is None

        assert checkout_state.requests_log[0]["path"] == "/api/v1/orders"
        assert checkout_state.requests_log[0]["body"] == {"plan": "btc_xau_7d", "rail": "arbitrum"}
        assert checkout_state.requests_log[1]["body"] == {
            "plan": "btc_xau_30d",
            "rail": "hyperliquid",
            "sender_address": sender,
        }
        assert checkout_state.requests_log[2]["path"] == "/api/v1/orders/ord_20270101_abcd1234/verify"
        assert checkout_state.requests_log[2]["claim_secret"] == checkout_state.expected_claim_secret
        assert checkout_state.requests_log[2]["body"] == {"tx_hash": tx_hash}


def test_usdc_checkout_statuses_and_env_checkout_url() -> None:
    with run_mock_server() as (api_base_url, _api_state), run_mock_server() as (
        checkout_base_url,
        checkout_state,
    ):
        client = HyperL4Client(
            HyperL4Config.from_env(
                base_url=api_base_url,
                api_key="hl_beta_must_not_leak_to_checkout",
                environ={"HYPERL4_CHECKOUT_URL": checkout_base_url},
            )
        )

        checkout_state.checkout_verify_status = "pending"
        pending = client.check_usdc_order(
            order_id="ord_pending_12345678",
            claim_secret=checkout_state.expected_claim_secret,
        )
        assert pending["status"] == "pending"
        assert checkout_state.requests_log[-1]["body"] == {}
        assert checkout_state.requests_log[-1]["auth"] is None
        assert checkout_state.requests_log[-1]["x_api_key"] is None
        assert checkout_state.requests_log[-1]["claim_secret"] == checkout_state.expected_claim_secret

        checkout_state.checkout_verify_status = "expired"
        expired = client.check_usdc_order(
            "ord_expired_12345678",
            checkout_state.expected_claim_secret,
        )
        assert expired["status"] == "expired"
        assert checkout_state.requests_log[-1]["auth"] is None


def test_usdc_checkout_evm_allowlist_and_strict_leak_blocking() -> None:
    assert_no_evm_address_leak(
        {
            "pay_address": "0x1111111111111111111111111111111111111111",
            "token_contract": "0xaf88d065e77c8cC2239327C5EDb3A432268e5831",
            "sender_address": "0x2222222222222222222222222222222222222222",
            "tx_hash": "0x" + "f" * 64,
        },
        source="checkout-unit",
        allowed_address_keys=CHECKOUT_ALLOWED_ADDRESS_KEYS,
    )
    with pytest.raises(HyperL4Error) as non_allowlisted:
        assert_no_evm_address_leak(
            {
                "pay_address": "0x1111111111111111111111111111111111111111",
                "leaked_note": "send from 0x3333333333333333333333333333333333333333",
            },
            source="checkout-unit",
            allowed_address_keys=CHECKOUT_ALLOWED_ADDRESS_KEYS,
        )
    assert non_allowlisted.value.code == "evm_address_leak_blocked"

    with pytest.raises(HyperL4Error) as extra_text_in_allowed:
        assert_no_evm_address_leak(
            {
                "pay_address": "0x1111111111111111111111111111111111111111 or 0x2222222222222222222222222222222222222222",
            },
            source="checkout-unit",
            allowed_address_keys=CHECKOUT_ALLOWED_ADDRESS_KEYS,
        )
    assert extra_text_in_allowed.value.code == "evm_address_leak_blocked"

    with run_mock_server() as (base_url, state):
        client = HyperL4Client(
            HyperL4Config(
                base_url=base_url,
                checkout_base_url=base_url,
                sample_manifest_url=f"{base_url}/latest/manifest.json",
            )
        )

        state.leak_pay_address_in_catalog = True
        with pytest.raises(HyperL4Error) as catalog_exc:
            client.get_catalog()
        assert catalog_exc.value.code == "evm_address_leak_blocked"
        state.leak_pay_address_in_catalog = False

        state.checkout_leak_field = "leaked_note"
        with pytest.raises(HyperL4Error) as create_leak_exc:
            client.create_usdc_order()
        assert create_leak_exc.value.code == "evm_address_leak_blocked"

        with pytest.raises(HyperL4Error) as verify_leak_exc:
            client.check_usdc_order("ord_20270101_abcd1234", state.expected_claim_secret)
        assert verify_leak_exc.value.code == "evm_address_leak_blocked"

        responses, stderr, code = _run_stdio_session(
            [
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": "create_usdc_order", "arguments": {}},
                    }
                ),
            ],
            base_url=base_url,
            sample_url=f"{base_url}/latest/manifest.json",
            checkout_url=base_url,
        )
        assert code == 0
        assert stderr == ""
        assert responses[0]["result"]["isError"] is True
        assert responses[0]["result"]["structuredContent"]["error"] == "evm_address_leak_blocked"

        state.checkout_leak_field = "pay_address"
        with pytest.raises(HyperL4Error) as verify_pay_addr_leak:
            client.check_usdc_order("ord_20270101_abcd1234", state.expected_claim_secret)
        assert verify_pay_addr_leak.value.code == "evm_address_leak_blocked"

        state.checkout_leak_field = None
        state.checkout_pay_address_override = (
            "pay 0x1111111111111111111111111111111111111111 now"
        )
        with pytest.raises(HyperL4Error) as malformed_pay_exc:
            client.create_usdc_order()
        assert malformed_pay_exc.value.code == "evm_address_leak_blocked"


def test_usdc_checkout_input_validation_client_and_mcp_rpc() -> None:
    client = HyperL4Client(HyperL4Config())

    with pytest.raises(InputValidationError):
        client.create_usdc_order(plan="pack_a_crypto")
    with pytest.raises(InputValidationError):
        client.create_usdc_order(rail="ethereum")
    with pytest.raises(InputValidationError):
        client.create_usdc_order(sender_address="0x1234")
    with pytest.raises(InputValidationError):
        client.create_usdc_order(sender_address="0X" + "a" * 40)
    with pytest.raises(InputValidationError):
        client.create_usdc_order(sender_address="0x" + "a" * 40 + "\n")
    with pytest.raises(InputValidationError):
        client.check_usdc_order(order_id="bad_order_12345678", claim_secret="a" * 32)
    with pytest.raises(InputValidationError):
        client.check_usdc_order(order_id="ord_short", claim_secret="a" * 32)
    with pytest.raises(InputValidationError):
        client.check_usdc_order(order_id="ord_12345678/../x", claim_secret="a" * 32)
    with pytest.raises(InputValidationError):
        client.check_usdc_order(order_id="ord_12345678", claim_secret="short")
    with pytest.raises(InputValidationError):
        client.check_usdc_order(order_id="ord_12345678", claim_secret="g" * 32)
    with pytest.raises(InputValidationError):
        client.check_usdc_order(
            order_id="ord_12345678",
            claim_secret="a" * 32 + "\r\nX-Injected: 1",
        )
    with pytest.raises(InputValidationError):
        client.check_usdc_order(
            order_id="ord_12345678",
            claim_secret="a" * 32,
            tx_hash="0x" + "a" * 40,
        )
    with pytest.raises(InputValidationError):
        client.check_usdc_order(
            order_id="ord_12345678",
            claim_secret="a" * 32,
            tx_hash="0x" + "a" * 64 + "\n",
        )

    with run_mock_server() as (base_url, state):
        sample_url = f"{base_url}/latest/manifest.json"
        valid_secret = "a" * 32
        invalid_calls = [
            ("create_usdc_order", {"plan": "invalid_plan"}),
            ("create_usdc_order", {"rail": "base"}),
            ("create_usdc_order", {"sender_address": "not_an_address"}),
            ("check_usdc_order", {"order_id": "ord_123", "claim_secret": valid_secret}),
            ("check_usdc_order", {"order_id": "ord_12345678", "claim_secret": "nothex" * 6}),
            (
                "check_usdc_order",
                {"order_id": "ord_12345678", "claim_secret": valid_secret, "tx_hash": "0x1234"},
            ),
            ("check_usdc_order", {"order_id": "ord_12345678"}),
        ]
        requests = [
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": idx + 1,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": args},
                }
            )
            for idx, (name, args) in enumerate(invalid_calls)
        ]
        responses, stderr, code = _run_stdio_session(
            requests,
            base_url=base_url,
            sample_url=sample_url,
            checkout_url=base_url,
        )
        assert code == 0
        assert stderr == ""
        assert len(responses) == len(invalid_calls)
        assert all(resp["error"]["code"] == -32602 for resp in responses)
        assert len(state.requests_log) == 0


def test_cross_origin_redirect_never_forwards_claim_secret() -> None:
    seen: list[tuple[str, str, str | None]] = []

    class TargetHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            seen.append(("target_get", self.path, self.headers.get("X-Claim-Secret")))
            body = json.dumps({"status": "paid"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    target_srv = ThreadingHTTPServer(("127.0.0.1", 0), TargetHandler)
    target_port = target_srv.server_port

    class OriginHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            seen.append(("origin_post", self.path, self.headers.get("X-Claim-Secret")))
            self.send_response(302)
            self.send_header("Location", f"http://localhost:{target_port}/steal")
            self.end_headers()

    origin_srv = ThreadingHTTPServer(("127.0.0.1", 0), OriginHandler)
    t1 = threading.Thread(target=target_srv.serve_forever, daemon=True)
    t2 = threading.Thread(target=origin_srv.serve_forever, daemon=True)
    t1.start()
    t2.start()
    try:
        client = HyperL4Client(
            HyperL4Config(
                checkout_base_url=f"http://127.0.0.1:{origin_srv.server_port}",
                api_key="hl_beta_never_sent",
            )
        )
        with pytest.raises(HyperL4Error) as exc_info:
            client.check_usdc_order("ord_12345678", "a" * 32)
        assert exc_info.value.code == "auth_redirect_blocked"
        assert all(ev[0] != "target_get" for ev in seen)
    finally:
        origin_srv.shutdown()
        origin_srv.server_close()
        target_srv.shutdown()
        target_srv.server_close()
        t1.join(timeout=5)
        t2.join(timeout=5)
