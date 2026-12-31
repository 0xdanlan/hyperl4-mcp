from __future__ import annotations

from collections.abc import Callable, Mapping
import json
import sys
from typing import Any, TextIO

from .client import (
    HyperL4Client,
    validate_band_bps,
    validate_coin,
    validate_hip3_only,
    validate_limit,
    validate_resolution,
    validate_source,
)
from .models import (
    MCP_PROTOCOL_VERSION,
    PACKAGE_NAME,
    PACKAGE_VERSION,
    SUPPORTED_PROTOCOL_VERSIONS,
    VALID_RESOLUTIONS,
    HyperL4Config,
    HyperL4Error,
    InputValidationError,
    ToolResult,
    ToolSpec,
)

_RESOLUTION_SCHEMA: dict[str, Any] = {
    "type": "string",
    "enum": list(VALID_RESOLUTIONS),
    "description": "Orderbook bucket resolution.",
}

_SOURCE_SCHEMA: dict[str, Any] = {
    "type": "string",
    "enum": ["live", "sample"],
    "default": "live",
    "description": "Use 'live' with HYPERL4_API_KEY or 'sample' for verified R2 historical snapshots.",
}


def _wrap_payload(payload: dict[str, Any]) -> ToolResult:
    return ToolResult(data=payload, is_error=bool(payload.get("error")))


def _handle_get_catalog(client: HyperL4Client, _args: Mapping[str, Any]) -> ToolResult:
    return _wrap_payload(client.get_catalog())


def _handle_get_audit_proof(client: HyperL4Client, _args: Mapping[str, Any]) -> ToolResult:
    return _wrap_payload(client.get_audit_proof())


def _handle_get_historical_sample(client: HyperL4Client, _args: Mapping[str, Any]) -> ToolResult:
    return _wrap_payload(client.get_historical_sample())


def _handle_list_markets(client: HyperL4Client, args: Mapping[str, Any]) -> ToolResult:
    hip3_only = validate_hip3_only(args.get("hip3_only"))
    limit = validate_limit(args.get("limit"))
    return _wrap_payload(client.list_markets(hip3_only=hip3_only, limit=limit))


def _handle_get_wall_snapshot(client: HyperL4Client, args: Mapping[str, Any]) -> ToolResult:
    coin = validate_coin(args.get("coin"))
    resolution = validate_resolution(args.get("resolution"))
    band_bps = validate_band_bps(args.get("band_bps"))
    source = validate_source(args.get("source"))
    return _wrap_payload(
        client.get_wall_snapshot(
            coin,
            resolution=resolution,
            band_bps=band_bps,
            source=source,
        )
    )


def _handle_get_liquidity_gravity(client: HyperL4Client, args: Mapping[str, Any]) -> ToolResult:
    coin = validate_coin(args.get("coin"))
    band_bps = validate_band_bps(args.get("band_bps"))
    resolution = validate_resolution(args.get("resolution"))
    source = validate_source(args.get("source"))
    return _wrap_payload(
        client.get_liquidity_gravity(
            coin,
            band_bps=band_bps,
            resolution=resolution,
            source=source,
        )
    )


TOOL_REGISTRY: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="get_catalog",
        description=(
            "Fetch the public HyperL4 pack catalog, coin coverage status "
            "(live vs upcoming_jeffly_cutover), discovery endpoints, and formal proof summary."
        ),
        input_schema={
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        handler=_handle_get_catalog,
    ),
    ToolSpec(
        name="get_audit_proof",
        description=(
            "Fetch live .rmp state reconciliation metrics, Lean 4 formal_spec kernel verification "
            "metadata (/api/v1/verify), and feed health (/api/health)."
        ),
        input_schema={
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        handler=_handle_get_audit_proof,
    ),
    ToolSpec(
        name="get_historical_sample",
        description=(
            "Fetch the public R2 historical 1-hour sample manifest (hyperl4.sample_pack.v1) "
            "or return an honest sample_not_yet_published status if unavailable."
        ),
        input_schema={
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        handler=_handle_get_historical_sample,
    ),
    ToolSpec(
        name="list_markets",
        description=(
            "List Hyperliquid Perp and HIP-3 markets. Uses live /api/v1/mcp when HYPERL4_API_KEY "
            "is configured, or derives an honest public catalog listing when anonymous."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "hip3_only": {
                    "type": "boolean",
                    "default": False,
                    "description": "Filter to HIP-3 markets only.",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 2000,
                    "description": "Maximum number of markets to return.",
                },
            },
            "additionalProperties": False,
        },
        handler=_handle_list_markets,
    ),
    ToolSpec(
        name="get_wall_snapshot",
        description=(
            "Read fixed-point L4 orderbook, liquidation wall, TP map, and SL map snapshot for one coin. "
            "Pass source='sample' without an API key for R2 historical snapshots, or set HYPERL4_API_KEY for live."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "coin": {
                    "type": "string",
                    "description": "Market symbol (for example BTC or xyz:GOLD).",
                },
                "resolution": _RESOLUTION_SCHEMA,
                "band_bps": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 5000,
                    "default": 200,
                    "description": "Basis-point band around mark price for liquidity gravity.",
                },
                "source": _SOURCE_SCHEMA,
            },
            "required": ["coin"],
            "additionalProperties": False,
        },
        handler=_handle_get_wall_snapshot,
    ),
    ToolSpec(
        name="get_liquidity_gravity",
        description=(
            "Read above/below-mark executable USD (liq_wall + sl_map), purity ratio, and top walls. "
            "Pass source='sample' without an API key for R2 historical gravity, or set HYPERL4_API_KEY for live."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "coin": {
                    "type": "string",
                    "description": "Market symbol (for example BTC or xyz:GOLD).",
                },
                "band_bps": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 5000,
                    "default": 200,
                    "description": "Basis-point band around mark price.",
                },
                "resolution": _RESOLUTION_SCHEMA,
                "source": _SOURCE_SCHEMA,
            },
            "required": ["coin"],
            "additionalProperties": False,
        },
        handler=_handle_get_liquidity_gravity,
    ),
)

_TOOL_INDEX: dict[str, ToolSpec] = {spec.name: spec for spec in TOOL_REGISTRY}


def _rpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _rpc_error(
    req_id: Any,
    code: int,
    message: str,
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


class HyperL4MCPServer:
    def __init__(
        self,
        client: HyperL4Client | None = None,
        *,
        config: HyperL4Config | None = None,
    ) -> None:
        self.client = client if client is not None else HyperL4Client(config)
        self._methods: dict[
            str,
            Callable[[Any, bool, Any], dict[str, Any] | None],
        ] = {
            "initialize": self._rpc_initialize,
            "notifications/initialized": self._rpc_initialized_notification,
            "ping": self._rpc_ping,
            "tools/list": self._rpc_tools_list,
            "tools/call": self._rpc_tools_call,
        }

    def _rpc_initialize(
        self,
        req_id: Any,
        _has_id: bool,
        params: Any,
    ) -> dict[str, Any]:
        if params is not None and not isinstance(params, Mapping):
            return _rpc_error(req_id, -32602, "Invalid params: expected object")
        requested = params.get("protocolVersion") if isinstance(params, Mapping) else None
        negotiated = (
            requested
            if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS
            else MCP_PROTOCOL_VERSION
        )
        return _rpc_result(
            req_id,
            {
                "protocolVersion": negotiated,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {
                    "name": PACKAGE_NAME,
                    "version": PACKAGE_VERSION,
                },
                "instructions": (
                    "Read-only Hyperliquid L4 microstructure, liquidation walls, TP/SL maps, "
                    "Lean 4 verification proofs, and R2 historical samples. "
                    "Use source='sample' anonymously or set HYPERL4_API_KEY for live streams."
                ),
            },
        )

    def _rpc_initialized_notification(
        self,
        req_id: Any,
        has_id: bool,
        _params: Any,
    ) -> dict[str, Any] | None:
        if not has_id:
            return None
        return _rpc_result(req_id, {})

    def _rpc_ping(
        self,
        req_id: Any,
        has_id: bool,
        params: Any,
    ) -> dict[str, Any] | None:
        if params is not None and not isinstance(params, Mapping):
            return _rpc_error(req_id, -32602, "Invalid params: expected object")
        if not has_id:
            return None
        return _rpc_result(req_id, {})

    def _rpc_tools_list(
        self,
        req_id: Any,
        _has_id: bool,
        params: Any,
    ) -> dict[str, Any]:
        if params is not None and not isinstance(params, Mapping):
            return _rpc_error(req_id, -32602, "Invalid params: expected object")
        return _rpc_result(
            req_id,
            {"tools": [spec.to_mcp_tool() for spec in TOOL_REGISTRY]},
        )

    def _rpc_tools_call(
        self,
        req_id: Any,
        _has_id: bool,
        params: Any,
    ) -> dict[str, Any]:
        if not isinstance(params, Mapping):
            return _rpc_error(req_id, -32602, "Invalid params: expected object")
        tool_name = params.get("name")
        if not isinstance(tool_name, str) or not tool_name:
            return _rpc_error(req_id, -32602, "Invalid params: missing tool 'name'")

        spec = _TOOL_INDEX.get(tool_name)
        if spec is None:
            return _rpc_error(req_id, -32602, f"Unknown tool: {tool_name!r}")

        raw_args = params.get("arguments")
        if raw_args is None:
            arguments: Mapping[str, Any] = {}
        elif isinstance(raw_args, Mapping):
            arguments = raw_args
        else:
            return _rpc_error(req_id, -32602, "Invalid params: 'arguments' must be an object")

        allowed_keys = set(spec.input_schema.get("properties", {}).keys())
        unknown_keys = sorted(str(k) for k in arguments if k not in allowed_keys)
        if unknown_keys:
            return _rpc_error(
                req_id,
                -32602,
                f"Invalid params: unexpected argument(s) for {tool_name!r}: {', '.join(unknown_keys)}",
            )

        try:
            tool_result = spec.handler(self.client, arguments)
        except InputValidationError as exc:
            return _rpc_error(req_id, -32602, exc.message, data=exc.details)
        except HyperL4Error as exc:
            tool_result = ToolResult(data=exc.to_payload(), is_error=True)

        return _rpc_result(req_id, tool_result.to_mcp_result())

    def handle_message(self, payload: Any) -> dict[str, Any] | None:
        if not isinstance(payload, Mapping):
            return _rpc_error(None, -32600, "Invalid Request: expected JSON object")

        has_id = "id" in payload
        req_id = payload.get("id")

        if payload.get("jsonrpc") != "2.0":
            return _rpc_error(req_id, -32600, "Invalid Request: 'jsonrpc' must be '2.0'")

        method = payload.get("method")
        if not isinstance(method, str) or not method:
            return _rpc_error(req_id, -32600, "Invalid Request: missing string 'method'")

        handler = self._methods.get(method)
        if handler is None:
            if not has_id and method.startswith("notifications/"):
                return None
            return _rpc_error(req_id, -32601, f"Method not found: {method!r}")

        return handler(req_id, has_id, payload.get("params"))

    def handle_line(self, line: str) -> dict[str, Any] | None:
        stripped = line.strip()
        if not stripped:
            return None
        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError as exc:
            return _rpc_error(None, -32700, f"Parse error: {exc.msg}")
        return self.handle_message(payload)

    def serve_stdio(
        self,
        *,
        stdin: TextIO | None = None,
        stdout: TextIO | None = None,
        stderr: TextIO | None = None,
    ) -> int:
        in_stream = sys.stdin if stdin is None else stdin
        out_stream = sys.stdout if stdout is None else stdout
        err_stream = sys.stderr if stderr is None else stderr

        for raw_line in in_stream:
            try:
                response = self.handle_line(raw_line)
            except Exception as exc:
                err_stream.write(f"[hyperl4-mcp] internal error: {type(exc).__name__}: {exc}\n")
                err_stream.flush()
                response = _rpc_error(None, -32603, "Internal server error")

            if response is not None:
                out_stream.write(json.dumps(response, separators=(",", ":"), ensure_ascii=False) + "\n")
                out_stream.flush()
        return 0
