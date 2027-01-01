from __future__ import annotations

from collections.abc import Mapping
import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .models import (
    CHECKOUT_CLAIM_SECRET_RE,
    CHECKOUT_ORDER_ID_RE,
    CHECKOUT_SENDER_ADDRESS_RE,
    CHECKOUT_TX_HASH_RE,
    COIN_RE,
    EVM_ADDRESS_RE,
    EXPECTED_SAMPLE_PACK_SCHEMA,
    EXPECTED_SAMPLE_PREVIEW_SCHEMA,
    HISTORICAL_SAMPLE_ORIGIN,
    VALID_CHECKOUT_PLANS,
    VALID_CHECKOUT_RAILS,
    VALID_RESOLUTIONS,
    DataSource,
    HyperL4Config,
    HyperL4Error,
    InputValidationError,
    validate_http_url,
)

MAX_RESPONSE_BYTES = 10 * 1024 * 1024
MAX_ERROR_BODY_BYTES = 4096
CHECKOUT_CREATE_ALLOWED_ADDRESS_KEYS: frozenset[str] = frozenset(
    {"pay_address", "token_contract", "sender_address"}
)
CHECKOUT_CHECK_ALLOWED_ADDRESS_KEYS: frozenset[str] = frozenset({"sender_address"})
CHECKOUT_ALLOWED_ADDRESS_KEYS: frozenset[str] = CHECKOUT_CREATE_ALLOWED_ADDRESS_KEYS
_SENSITIVE_AUTH_HEADERS: frozenset[str] = frozenset(
    {"authorization", "x-api-key", "x-claim-secret"}
)

_HTTP_STATUS_CODES: dict[int, str] = {
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    429: "rate_limited",
}


def validate_coin(value: Any) -> str:
    if not isinstance(value, str):
        raise InputValidationError("'coin' must be a non-empty string")
    cleaned = value.strip()
    if not cleaned or not COIN_RE.match(cleaned) or EVM_ADDRESS_RE.search(cleaned):
        raise InputValidationError(
            "'coin' must be a valid market symbol (for example BTC or xyz:GOLD)"
        )
    return cleaned


def validate_resolution(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or value not in VALID_RESOLUTIONS:
        allowed = ", ".join(VALID_RESOLUTIONS)
        raise InputValidationError(f"'resolution' must be one of: {allowed}")
    return value


def validate_band_bps(value: Any, *, default: int = 200) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > 5000:
        raise InputValidationError("'band_bps' must be an integer in [1, 5000]")
    return value


def validate_source(value: Any, *, default: DataSource = "live") -> DataSource:
    if value is None:
        return default
    if value not in ("live", "sample"):
        raise InputValidationError("'source' must be either 'live' or 'sample'")
    return value


def validate_hip3_only(value: Any) -> bool:
    if value is None:
        return False
    if not isinstance(value, bool):
        raise InputValidationError("'hip3_only' must be a boolean")
    return value


def validate_limit(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > 2000:
        raise InputValidationError("'limit' must be an integer in [1, 2000]")
    return value


def validate_checkout_plan(value: Any, *, default: str = "btc_xau_7d") -> str:
    if value is None:
        return default
    if not isinstance(value, str) or value not in VALID_CHECKOUT_PLANS:
        allowed = ", ".join(VALID_CHECKOUT_PLANS)
        raise InputValidationError(f"'plan' must be one of: {allowed}")
    return value


def validate_checkout_rail(value: Any, *, default: str = "arbitrum") -> str:
    if value is None:
        return default
    if not isinstance(value, str) or value not in VALID_CHECKOUT_RAILS:
        allowed = ", ".join(VALID_CHECKOUT_RAILS)
        raise InputValidationError(f"'rail' must be one of: {allowed}")
    return value


def validate_sender_address(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not CHECKOUT_SENDER_ADDRESS_RE.match(value):
        raise InputValidationError("'sender_address' must match ^0x[0-9a-fA-F]{40}$")
    return value


def validate_order_id(value: Any) -> str:
    if not isinstance(value, str) or not CHECKOUT_ORDER_ID_RE.match(value):
        raise InputValidationError("'order_id' must match ^ord_[A-Za-z0-9_-]{8,64}$")
    return value


def validate_claim_secret(value: Any) -> str:
    if not isinstance(value, str) or not CHECKOUT_CLAIM_SECRET_RE.match(value):
        raise InputValidationError("'claim_secret' must match ^(?:cs_)?[0-9a-fA-F]{32,128}$")
    return value


def validate_tx_hash(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not CHECKOUT_TX_HASH_RE.match(value):
        raise InputValidationError("'tx_hash' must match ^0x[0-9a-fA-F]{64}$")
    return value


def assert_no_evm_address_leak(
    payload: Any,
    *,
    source: str,
    allowed_address_keys: frozenset[str] = frozenset(),
) -> None:
    stack: list[Any] = [payload]
    while stack:
        current = stack.pop()
        if isinstance(current, str):
            if EVM_ADDRESS_RE.search(current):
                raise HyperL4Error(
                    "evm_address_leak_blocked",
                    f"Blocked {source} response containing a 0x EVM address",
                )
        elif isinstance(current, Mapping):
            for key, val in current.items():
                if isinstance(key, str) and EVM_ADDRESS_RE.search(key):
                    raise HyperL4Error(
                        "evm_address_leak_blocked",
                        f"Blocked {source} response containing a 0x EVM address key",
                    )
                if (
                    isinstance(key, str)
                    and key in allowed_address_keys
                    and isinstance(val, str)
                    and EVM_ADDRESS_RE.fullmatch(val)
                ):
                    continue
                stack.append(val)
        elif isinstance(current, (list, tuple)):
            stack.extend(current)


def _map_http_error(exc: HTTPError, url: str) -> HyperL4Error:
    status = int(exc.code)
    raw_body = b""
    try:
        raw_body = exc.read(MAX_ERROR_BODY_BYTES)
    except OSError:
        raw_body = b""

    upstream_detail: str | None = None
    if raw_body:
        text = raw_body.decode("utf-8", errors="replace").strip()
        if text and not EVM_ADDRESS_RE.search(text):
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                upstream_detail = text[:240]
            else:
                if isinstance(parsed, Mapping):
                    candidate = parsed.get("message") or parsed.get("error") or parsed.get("detail")
                    if isinstance(candidate, str) and not EVM_ADDRESS_RE.search(candidate):
                        upstream_detail = candidate[:240]

    code = _HTTP_STATUS_CODES.get(
        status,
        "upstream_server_error" if status >= 500 else "upstream_http_error",
    )
    msg = f"HTTP {status} from {url}"
    if upstream_detail:
        msg = f"{msg}: {upstream_detail}"
    return HyperL4Error(code, msg, status_code=status)


def _build_anonymous_markets(
    catalog: Mapping[str, Any],
    *,
    hip3_only: bool,
    limit: int | None,
) -> dict[str, Any]:
    live_coins_raw = catalog.get("live_coins")
    live_coins = [c for c in live_coins_raw if isinstance(c, str)] if isinstance(live_coins_raw, list) else []
    live_set = set(live_coins)

    by_coin: dict[str, dict[str, Any]] = {}
    order: list[str] = []

    packs = catalog.get("packs")
    if isinstance(packs, list):
        for pack in packs:
            if not isinstance(pack, Mapping):
                continue
            pack_id = pack.get("id")
            coins = pack.get("coins")
            if not isinstance(coins, list):
                continue
            for item in coins:
                if not isinstance(item, Mapping):
                    continue
                coin = item.get("coin") or item.get("symbol")
                if not isinstance(coin, str) or not coin:
                    continue
                existing = by_coin.get(coin)
                if existing is None:
                    status = item.get("status")
                    if not isinstance(status, str) or not status:
                        status = "live" if coin in live_set else "upcoming_jeffly_cutover"
                    is_hip3 = bool(item.get("is_hip3")) if "is_hip3" in item else (":" in coin)
                    entry: dict[str, Any] = {
                        "coin": coin,
                        "symbol": item.get("symbol", coin),
                        "dex": item.get("dex", coin.split(":", 1)[0] if ":" in coin else "perp"),
                        "is_hip3": is_hip3,
                        "status": status,
                        "pack_ids": [pack_id] if isinstance(pack_id, str) else [],
                    }
                    for ref_key in ("ref_24h_vol_m", "ref_oi_m", "ref_date_utc"):
                        if ref_key in item:
                            entry[ref_key] = item[ref_key]
                    by_coin[coin] = entry
                    order.append(coin)
                elif isinstance(pack_id, str) and pack_id not in existing["pack_ids"]:
                    existing["pack_ids"].append(pack_id)

    for coin in live_coins:
        if coin not in by_coin:
            by_coin[coin] = {
                "coin": coin,
                "symbol": coin,
                "dex": coin.split(":", 1)[0] if ":" in coin else "perp",
                "is_hip3": ":" in coin,
                "status": "live",
                "pack_ids": [],
            }
            order.append(coin)

    filtered = [
        by_coin[coin]
        for coin in order
        if not hip3_only or bool(by_coin[coin]["is_hip3"])
    ]
    live_count = sum(1 for item in filtered if item["status"] == "live")
    upcoming_count = len(filtered) - live_count
    sliced = filtered[:limit] if limit is not None else filtered

    return {
        "auth_mode": "public_anonymous",
        "source": "catalog",
        "total_count": len(filtered),
        "live_count": live_count,
        "upcoming_count": upcoming_count,
        "count": len(sliced),
        "live_coins": [c for c in live_coins if not hip3_only or ":" in c],
        "coins": sliced,
        "note": (
            "Derived from public /api/v1/catalog (distinguishing live vs upcoming_jeffly_cutover). "
            "Set HYPERL4_API_KEY to unlock real-time per-market mark price, +-2% executable walls, and ingest lag."
        ),
    }


def _lookup_sample_coin(
    coins: Mapping[str, Any],
    requested_coin: str,
) -> tuple[str, Mapping[str, Any]] | None:
    exact = coins.get(requested_coin)
    if isinstance(exact, Mapping):
        return requested_coin, exact
    lowered = requested_coin.lower()
    for name, entry in coins.items():
        if isinstance(name, str) and name.lower() == lowered and isinstance(entry, Mapping):
            return name, entry
    return None


def _extract_remote_mcp_payload(
    rpc_response: Mapping[str, Any],
    tool_name: str,
) -> dict[str, Any]:
    rpc_error = rpc_response.get("error")
    if isinstance(rpc_error, Mapping):
        message = str(rpc_error.get("message") or f"Remote MCP error for {tool_name}")
        details: dict[str, Any] = {"rpc_code": rpc_error.get("code")}
        if isinstance(rpc_error.get("data"), Mapping):
            details["data"] = dict(rpc_error["data"])
        raise HyperL4Error("remote_mcp_error", message, details=details)

    result = rpc_response.get("result")
    if not isinstance(result, Mapping):
        raise HyperL4Error(
            "invalid_remote_mcp_response",
            f"Remote MCP response for {tool_name} is missing 'result'",
        )

    structured = result.get("structuredContent")
    if isinstance(structured, Mapping):
        payload = dict(structured)
    else:
        content = result.get("content")
        payload = _parse_text_content(content, tool_name)

    if result.get("isError"):
        msg = str(payload.get("message") or payload.get("error") or f"Remote tool {tool_name} returned an error")
        raise HyperL4Error("remote_tool_error", msg, details=payload)

    return payload


def _parse_text_content(content: Any, tool_name: str) -> dict[str, Any]:
    if isinstance(content, list) and content:
        first = content[0]
        if isinstance(first, Mapping) and isinstance(first.get("text"), str):
            text = first["text"]
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                return {"text": text}
            if isinstance(parsed, Mapping):
                return dict(parsed)
            return {"value": parsed}
    raise HyperL4Error(
        "invalid_remote_mcp_response",
        f"Remote MCP result for {tool_name} had no structuredContent or JSON text content",
    )


def _url_origin(url: str) -> tuple[str, str, int]:
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if parsed.port is not None:
        port = parsed.port
    elif scheme == "https":
        port = 443
    elif scheme == "http":
        port = 80
    else:
        port = 0
    return scheme, host, port


class _SafeRedirectHandler(HTTPRedirectHandler):
    def __init__(self, *, allow_cross_origin: bool) -> None:
        self._allow_cross_origin = allow_cross_origin

    def redirect_request(
        self,
        req: Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> Request | None:
        target_url = urljoin(req.full_url, newurl)
        src_scheme, src_host, src_port = _url_origin(req.full_url)
        dst_scheme, dst_host, dst_port = _url_origin(target_url)

        if dst_scheme not in ("http", "https") or not dst_host:
            raise HyperL4Error(
                "redirect_blocked",
                f"Blocked redirect to unsupported target URL from {req.full_url}",
                status_code=code,
            )
        if src_scheme == "https" and dst_scheme == "http":
            raise HyperL4Error(
                "redirect_downgrade_blocked",
                f"Blocked HTTPS-to-HTTP redirect from {req.full_url}",
                status_code=code,
            )

        same_origin = (src_scheme, src_host, src_port) == (dst_scheme, dst_host, dst_port)
        has_auth = any(
            k.lower() in _SENSITIVE_AUTH_HEADERS
            for k in (*req.headers.keys(), *req.unredirected_hdrs.keys())
        )
        if not same_origin and (not self._allow_cross_origin or has_auth):
            raise HyperL4Error(
                "auth_redirect_blocked",
                f"Blocked cross-origin redirect for authenticated request from {req.full_url}",
                status_code=code,
            )

        redirected = super().redirect_request(req, fp, code, msg, headers, target_url)
        if redirected is not None and not same_origin:
            for hdr_dict in (redirected.headers, redirected.unredirected_hdrs):
                for key in list(hdr_dict.keys()):
                    if key.lower() in _SENSITIVE_AUTH_HEADERS or key.lower() == "cookie":
                        del hdr_dict[key]
        return redirected


class HyperL4Client:
    def __init__(self, config: HyperL4Config | None = None) -> None:
        self.config = config if config is not None else HyperL4Config.from_env()
        self._rpc_id = 0

    def _next_rpc_id(self) -> int:
        self._rpc_id += 1
        return self._rpc_id

    def _request_json(
        self,
        url: str,
        *,
        method: str = "GET",
        body: Mapping[str, Any] | None = None,
        send_auth: bool = False,
        extra_headers: Mapping[str, str] | None = None,
        allowed_address_keys: frozenset[str] = frozenset(),
    ) -> dict[str, Any]:
        headers: dict[str, str] = {
            "Accept": "application/json",
            "User-Agent": self.config.user_agent,
        }
        data_bytes: bytes | None = None
        if body is not None:
            data_bytes = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if extra_headers is not None:
            for key, value in extra_headers.items():
                if not send_auth and key.lower() in ("authorization", "x-api-key"):
                    raise ValueError("Cannot attach API auth headers when send_auth is False")
                headers[key] = value
        if send_auth and self.config.api_key is not None:
            headers["Authorization"] = f"Bearer {self.config.api_key}"

        req = Request(url, data=data_bytes, headers=headers, method=method)
        has_secret_header = send_auth or any(
            k.lower() in _SENSITIVE_AUTH_HEADERS for k in headers
        )
        opener = build_opener(_SafeRedirectHandler(allow_cross_origin=not has_secret_header))
        try:
            with opener.open(req, timeout=self.config.timeout_s) as resp:
                raw = resp.read(MAX_RESPONSE_BYTES + 1)
        except HyperL4Error:
            raise
        except HTTPError as exc:
            raise _map_http_error(exc, url) from exc
        except (URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise HyperL4Error("network_error", f"Request failed for {url}: {reason}") from exc

        if len(raw) > MAX_RESPONSE_BYTES:
            raise HyperL4Error(
                "response_too_large",
                f"Response from {url} exceeded {MAX_RESPONSE_BYTES} byte limit",
            )

        try:
            text = raw.decode("utf-8")
            parsed = json.loads(text)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HyperL4Error(
                "invalid_json_response",
                f"Response from {url} was not valid UTF-8 JSON",
            ) from exc

        if not isinstance(parsed, Mapping):
            raise HyperL4Error(
                "invalid_json_response",
                f"Response from {url} must be a JSON object",
            )

        assert_no_evm_address_leak(parsed, source=url, allowed_address_keys=allowed_address_keys)
        return dict(parsed)

    def _call_remote_mcp_tool(
        self,
        tool_name: str,
        arguments: Mapping[str, Any],
    ) -> dict[str, Any]:
        rpc_body = {
            "jsonrpc": "2.0",
            "id": self._next_rpc_id(),
            "method": "tools/call",
            "params": {
                "name": tool_name,
                "arguments": dict(arguments),
            },
        }
        rpc_response = self._request_json(
            f"{self.config.base_url}/api/v1/mcp",
            method="POST",
            body=rpc_body,
            send_auth=True,
        )
        return _extract_remote_mcp_payload(rpc_response, tool_name)

    def get_catalog(self) -> dict[str, Any]:
        data = self._request_json(f"{self.config.base_url}/api/v1/catalog")
        discovery = data.get("discovery")
        free_sample = data.get("free_sample")
        has_sample_manifest = bool(
            data.get("sample_manifest_url")
            or (isinstance(free_sample, Mapping) and free_sample.get("manifest_url"))
            or (
                isinstance(discovery, Mapping)
                and (
                    discovery.get("sample_manifest_url")
                    or discovery.get("free_sample_manifest_url")
                )
            )
        )
        if not has_sample_manifest:
            data = dict(data)
            data["configured_sample_manifest_url"] = self.config.sample_manifest_url
        return data

    def get_audit_proof(self) -> dict[str, Any]:
        verify = self._request_json(f"{self.config.base_url}/api/v1/verify")
        health = self._request_json(f"{self.config.base_url}/api/health")
        return {
            "auth_mode": self.config.auth_mode,
            "formal_spec": verify.get("formal_spec"),
            "rmp_reconciliation": verify.get("rmp_reconciliation"),
            "upstream_connected": health.get("upstream_connected", verify.get("upstream_connected")),
            "coin_count": health.get("coin_count", verify.get("coin_count")),
            "audit_heartbeats": verify.get("audit_heartbeats", health.get("audit_heartbeats")),
            "verify": verify,
            "health": health,
        }

    def get_historical_sample(self) -> dict[str, Any]:
        try:
            manifest = self._request_json(self.config.sample_manifest_url)
        except HyperL4Error as exc:
            if exc.status_code == 404 or exc.code == "network_error":
                return {
                    "status": "sample_not_yet_published",
                    "manifest_url": self.config.sample_manifest_url,
                    "reason": exc.code,
                    "note": (
                        "The public R2 historical sample pack is not yet published or reachable at "
                        "manifest_url. No download URLs are fabricated."
                    ),
                }
            raise

        if manifest.get("schema") != EXPECTED_SAMPLE_PACK_SCHEMA:
            raise HyperL4Error(
                "invalid_sample_manifest_schema",
                f"Expected schema {EXPECTED_SAMPLE_PACK_SCHEMA!r}, got {manifest.get('schema')!r}",
            )
        if "manifest_url" not in manifest:
            manifest["manifest_url"] = self.config.sample_manifest_url
        return manifest

    def list_markets(
        self,
        *,
        hip3_only: bool = False,
        limit: int | None = None,
    ) -> dict[str, Any]:
        clean_hip3 = validate_hip3_only(hip3_only)
        clean_limit = validate_limit(limit)

        if self.config.api_key is not None:
            args: dict[str, Any] = {"hip3_only": clean_hip3}
            if clean_limit is not None:
                args["limit"] = clean_limit
            payload = self._call_remote_mcp_tool("list_markets", args)
            if "auth_mode" not in payload:
                payload["auth_mode"] = "authenticated"
            return payload

        catalog = self._request_json(f"{self.config.base_url}/api/v1/catalog")
        return _build_anonymous_markets(catalog, hip3_only=clean_hip3, limit=clean_limit)

    def _load_sample_checkpoint(
        self,
        coin: str,
    ) -> tuple[str | None, Mapping[str, Any] | None, str | None, dict[str, Any] | None]:
        manifest = self.get_historical_sample()
        if manifest.get("status") == "sample_not_yet_published":
            return None, None, None, {
                "error": "sample_not_yet_published",
                "coin": coin,
                "manifest_url": self.config.sample_manifest_url,
                "note": manifest["note"],
            }

        raw_preview_url = manifest.get("preview_checkpoints_url")
        if not isinstance(raw_preview_url, str) or not raw_preview_url.strip():
            return None, None, None, {
                "error": "sample_not_yet_published",
                "coin": coin,
                "manifest_url": self.config.sample_manifest_url,
                "note": "Sample manifest does not publish preview_checkpoints_url yet.",
            }

        preview_url = validate_http_url(raw_preview_url, field_name="preview_checkpoints_url")
        try:
            preview = self._request_json(preview_url)
        except HyperL4Error as exc:
            if exc.status_code == 404 or exc.code == "network_error":
                return None, None, preview_url, {
                    "error": "sample_not_yet_published",
                    "coin": coin,
                    "manifest_url": self.config.sample_manifest_url,
                    "preview_checkpoints_url": preview_url,
                    "note": "Sample preview checkpoints file is not yet reachable.",
                }
            raise

        if preview.get("schema") != EXPECTED_SAMPLE_PREVIEW_SCHEMA:
            raise HyperL4Error(
                "invalid_sample_preview_schema",
                f"Expected schema {EXPECTED_SAMPLE_PREVIEW_SCHEMA!r}, got {preview.get('schema')!r}",
            )

        coins = preview.get("coins")
        if not isinstance(coins, Mapping):
            raise HyperL4Error(
                "invalid_sample_preview_schema",
                "Sample preview JSON is missing 'coins' object",
            )

        matched = _lookup_sample_coin(coins, coin)
        if matched is None:
            return None, None, preview_url, {
                "error": "coin_not_in_sample",
                "coin": coin,
                "available_sample_coins": sorted(k for k in coins if isinstance(k, str)),
                "data_origin": HISTORICAL_SAMPLE_ORIGIN,
                "sample_manifest_url": self.config.sample_manifest_url,
                "hint": "Pass one of available_sample_coins with source='sample', or set HYPERL4_API_KEY for live pairs.",
            }

        matched_coin, coin_entry = matched
        checkpoints = coin_entry.get("checkpoints")
        if not isinstance(checkpoints, list) or not checkpoints or not isinstance(checkpoints[0], Mapping):
            raise HyperL4Error(
                "invalid_sample_preview_schema",
                f"Sample preview for {matched_coin!r} has no valid checkpoint entry",
            )

        selected: Mapping[str, Any] = checkpoints[0]
        default_utc = coin_entry.get("default_checkpoint_utc")
        if isinstance(default_utc, str) and default_utc.strip():
            for entry in checkpoints:
                if isinstance(entry, Mapping) and entry.get("checkpoint_utc") == default_utc:
                    selected = entry
                    break

        return matched_coin, selected, preview_url, None

    def _live_auth_required_payload(self, coin: str) -> dict[str, Any]:
        return {
            "error": "api_key_required_for_live_stream",
            "auth_mode": "public_anonymous",
            "coin": coin,
            "hint": (
                "Pass source='sample' to inspect verified 2026-12-23T14Z R2 sample snapshots "
                "for BTC or xyz:GOLD, call create_usdc_order for self-serve USDC checkout "
                f"({self.config.checkout_base_url}), or set HYPERL4_API_KEY for real-time Hyperliquid L4."
            ),
            "sample_manifest_url": self.config.sample_manifest_url,
            "checkout_url": self.config.checkout_base_url,
        }

    def create_usdc_order(
        self,
        plan: str = "btc_xau_7d",
        rail: str = "arbitrum",
        sender_address: str | None = None,
    ) -> dict[str, Any]:
        clean_plan = validate_checkout_plan(plan)
        clean_rail = validate_checkout_rail(rail)
        clean_sender = validate_sender_address(sender_address)

        body: dict[str, Any] = {"plan": clean_plan, "rail": clean_rail}
        if clean_sender is not None:
            body["sender_address"] = clean_sender

        payload = self._request_json(
            f"{self.config.checkout_base_url}/api/v1/orders",
            method="POST",
            body=body,
            send_auth=False,
            allowed_address_keys=CHECKOUT_CREATE_ALLOWED_ADDRESS_KEYS,
        )
        if "next_step" not in payload:
            amount = payload.get("amount_usdc")
            rail_name = payload.get("rail", clean_rail)
            amount_label = f"{amount} USDC" if amount is not None else "exact amount_usdc"
            payload["next_step"] = (
                f"Send the exact {amount_label} (unique $0.0001-$0.0099 micro-discount off list price) "
                f"on {rail_name} to pay_address before expires_at_utc, "
                "then call check_usdc_order with order_id and claim_secret (and optional tx_hash) "
                "to claim your HYPERL4_API_KEY. Save pay_address now; verify responses omit pay_address."
            )
        return payload

    def check_usdc_order(
        self,
        order_id: str,
        claim_secret: str,
        tx_hash: str | None = None,
    ) -> dict[str, Any]:
        clean_order_id = validate_order_id(order_id)
        clean_claim_secret = validate_claim_secret(claim_secret)
        clean_tx_hash = validate_tx_hash(tx_hash)

        body: dict[str, Any] = {}
        if clean_tx_hash is not None:
            body["tx_hash"] = clean_tx_hash

        return self._request_json(
            f"{self.config.checkout_base_url}/api/v1/orders/{clean_order_id}/verify",
            method="POST",
            body=body,
            send_auth=False,
            extra_headers={"X-Claim-Secret": clean_claim_secret},
            allowed_address_keys=CHECKOUT_CHECK_ALLOWED_ADDRESS_KEYS,
        )

    def get_wall_snapshot(
        self,
        coin: str,
        *,
        resolution: str | None = None,
        band_bps: int = 200,
        source: DataSource = "live",
    ) -> dict[str, Any]:
        clean_coin = validate_coin(coin)
        clean_resolution = validate_resolution(resolution)
        clean_band = validate_band_bps(band_bps)
        clean_source = validate_source(source)

        if clean_source == "live":
            if self.config.api_key is None:
                return self._live_auth_required_payload(clean_coin)
            args: dict[str, Any] = {"coin": clean_coin, "band_bps": clean_band}
            if clean_resolution is not None:
                args["resolution"] = clean_resolution
            return self._call_remote_mcp_tool("get_wall_snapshot", args)

        matched_coin, checkpoint, preview_url, error_payload = self._load_sample_checkpoint(clean_coin)
        if error_payload is not None or checkpoint is None or matched_coin is None:
            return error_payload or {
                "error": "sample_not_yet_published",
                "coin": clean_coin,
                "manifest_url": self.config.sample_manifest_url,
            }

        raw_snapshot = checkpoint.get("snapshot")
        if not isinstance(raw_snapshot, Mapping):
            raise HyperL4Error(
                "invalid_sample_preview_schema",
                f"Sample checkpoint for {matched_coin!r} is missing 'snapshot'",
            )

        payload: dict[str, Any] = dict(raw_snapshot)
        payload["coin"] = matched_coin
        payload["data_origin"] = HISTORICAL_SAMPLE_ORIGIN
        payload["auth_mode"] = self.config.auth_mode
        payload["checkpoint_utc"] = checkpoint.get("checkpoint_utc")
        payload["source_utc"] = checkpoint.get("source_utc")
        payload["sample_manifest_url"] = self.config.sample_manifest_url
        payload["preview_checkpoints_url"] = preview_url
        if "liquidity_gravity" not in payload and isinstance(checkpoint.get("liquidity_gravity_200bps"), Mapping):
            payload["liquidity_gravity"] = dict(checkpoint["liquidity_gravity_200bps"])
        if clean_band != 200:
            payload["requested_band_bps"] = clean_band
            payload["sample_band_bps_note"] = (
                f"R2 sample preview provides precomputed 200 bps gravity (requested band_bps={clean_band})."
            )
        if clean_resolution is not None and payload.get("resolution") not in (None, clean_resolution):
            payload["requested_resolution"] = clean_resolution
            payload["sample_resolution_note"] = (
                f"R2 sample preview provides resolution={payload.get('resolution')!r} "
                f"(requested {clean_resolution!r})."
            )
        return payload

    def get_liquidity_gravity(
        self,
        coin: str,
        *,
        band_bps: int = 200,
        resolution: str | None = None,
        source: DataSource = "live",
    ) -> dict[str, Any]:
        clean_coin = validate_coin(coin)
        clean_band = validate_band_bps(band_bps)
        clean_resolution = validate_resolution(resolution)
        clean_source = validate_source(source)

        if clean_source == "live":
            if self.config.api_key is None:
                return self._live_auth_required_payload(clean_coin)
            args: dict[str, Any] = {"coin": clean_coin, "band_bps": clean_band}
            if clean_resolution is not None:
                args["resolution"] = clean_resolution
            return self._call_remote_mcp_tool("get_liquidity_gravity", args)

        matched_coin, checkpoint, preview_url, error_payload = self._load_sample_checkpoint(clean_coin)
        if error_payload is not None or checkpoint is None or matched_coin is None:
            return error_payload or {
                "error": "sample_not_yet_published",
                "coin": clean_coin,
                "manifest_url": self.config.sample_manifest_url,
            }

        raw_gravity = checkpoint.get("liquidity_gravity_200bps")
        if not isinstance(raw_gravity, Mapping):
            raise HyperL4Error(
                "invalid_sample_preview_schema",
                f"Sample checkpoint for {matched_coin!r} is missing 'liquidity_gravity_200bps'",
            )

        payload: dict[str, Any] = dict(raw_gravity)
        payload["coin"] = matched_coin
        payload["band_bps"] = payload.get("band_bps", 200)
        payload["data_origin"] = HISTORICAL_SAMPLE_ORIGIN
        payload["auth_mode"] = self.config.auth_mode
        payload["checkpoint_utc"] = checkpoint.get("checkpoint_utc")
        payload["source_utc"] = checkpoint.get("source_utc")
        payload["sample_manifest_url"] = self.config.sample_manifest_url
        payload["preview_checkpoints_url"] = preview_url
        if clean_band != 200:
            payload["requested_band_bps"] = clean_band
            payload["note"] = (
                f"R2 sample preview provides precomputed 200 bps liquidity gravity "
                f"(requested band_bps={clean_band}). Set HYPERL4_API_KEY and source='live' for custom band_bps."
            )
        if clean_resolution is not None and payload.get("resolution") not in (None, clean_resolution):
            payload["requested_resolution"] = clean_resolution
        return payload
