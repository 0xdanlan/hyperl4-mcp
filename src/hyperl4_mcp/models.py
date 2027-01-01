from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
import json
import math
import os
import re
from typing import Any, Literal
from urllib.parse import urlparse

PACKAGE_NAME = "hyperl4-mcp"
PACKAGE_VERSION = "0.2.0"
MCP_PROTOCOL_VERSION = "2025-03-26"
SUPPORTED_PROTOCOL_VERSIONS: tuple[str, ...] = ("2025-03-26", "2024-11-05")

DEFAULT_BASE_URL = "https://liquidationwall.com"
DEFAULT_SAMPLE_MANIFEST_URL = "https://samples.liquidationwall.com/latest/manifest.json"
DEFAULT_CHECKOUT_BASE_URL = "https://pay.liquidationwall.com"
DEFAULT_TIMEOUT_S = 15.0
DEFAULT_USER_AGENT = f"{PACKAGE_NAME}/{PACKAGE_VERSION}"

VALID_RESOLUTIONS: tuple[str, ...] = (
    "fine_micro",
    "radial64_200bps",
    "bps_10",
    "bps_25",
    "bps_50",
    "bps_100",
)
VALID_CHECKOUT_PLANS: tuple[str, ...] = ("btc_xau_7d", "btc_xau_30d")
VALID_CHECKOUT_RAILS: tuple[str, ...] = ("arbitrum", "hyperliquid")

HISTORICAL_SAMPLE_ORIGIN = "HISTORICAL_SAMPLE_R2"
EXPECTED_SAMPLE_PACK_SCHEMA = "hyperl4.sample_pack.v1"
EXPECTED_SAMPLE_PREVIEW_SCHEMA = "hyperl4.sample_preview.v1"

EVM_ADDRESS_RE = re.compile(r"(?<![0-9a-fA-F])0[xX][0-9a-fA-F]{40}(?![0-9a-fA-F])")
COIN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:_-]{0,31}$")
CHECKOUT_SENDER_ADDRESS_RE = re.compile(r"\A0x[0-9a-fA-F]{40}\Z")
CHECKOUT_ORDER_ID_RE = re.compile(r"\Aord_[A-Za-z0-9_-]{8,64}\Z")
CHECKOUT_CLAIM_SECRET_RE = re.compile(r"\A(?:cs_)?[0-9a-fA-F]{32,128}\Z")
CHECKOUT_TX_HASH_RE = re.compile(r"\A0x[0-9a-fA-F]{64}\Z")

AuthMode = Literal["authenticated", "public_anonymous"]
DataSource = Literal["live", "sample"]


class HyperL4Error(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = dict(details) if details is not None else None

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "error": self.code,
            "message": self.message,
        }
        if self.status_code is not None:
            payload["status_code"] = self.status_code
        if self.details is not None:
            payload["details"] = self.details
        return payload


class InputValidationError(HyperL4Error):
    def __init__(self, message: str, *, details: Mapping[str, Any] | None = None) -> None:
        super().__init__("invalid_params", message, details=details)


def validate_http_url(raw: Any, *, field_name: str) -> str:
    if not isinstance(raw, str):
        raise InputValidationError(f"{field_name} must be a string")
    cleaned = raw.strip()
    if not cleaned or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise InputValidationError(f"{field_name} must be a valid http(s) URL without whitespace or control chars")
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise InputValidationError(f"{field_name} must use http or https with a host")
    if parsed.username is not None or parsed.password is not None:
        raise InputValidationError(f"{field_name} must not embed credentials in URL")
    return cleaned


@dataclass(frozen=True)
class HyperL4Config:
    base_url: str = DEFAULT_BASE_URL
    api_key: str | None = field(default=None, repr=False)
    sample_manifest_url: str = DEFAULT_SAMPLE_MANIFEST_URL
    timeout_s: float = DEFAULT_TIMEOUT_S
    user_agent: str = DEFAULT_USER_AGENT
    checkout_base_url: str = DEFAULT_CHECKOUT_BASE_URL

    def __post_init__(self) -> None:
        norm_base = validate_http_url(self.base_url, field_name="base_url").rstrip("/")
        norm_sample = validate_http_url(
            self.sample_manifest_url,
            field_name="sample_manifest_url",
        )
        norm_checkout = validate_http_url(
            self.checkout_base_url,
            field_name="checkout_base_url",
        ).rstrip("/")
        if self.api_key is None:
            norm_key: str | None = None
        else:
            if not isinstance(self.api_key, str):
                raise InputValidationError("api_key must be a string or None")
            stripped = self.api_key.strip()
            if any(ch.isspace() or ord(ch) < 32 or ord(ch) >= 127 for ch in stripped):
                raise InputValidationError(
                    "api_key must contain printable ASCII characters without whitespace or control characters"
                )
            norm_key = stripped or None

        if isinstance(self.timeout_s, bool) or not isinstance(self.timeout_s, (int, float)):
            raise InputValidationError("timeout_s must be a positive number")
        timeout_val = float(self.timeout_s)
        if not math.isfinite(timeout_val) or timeout_val <= 0:
            raise InputValidationError("timeout_s must be a finite positive number")

        if not isinstance(self.user_agent, str) or not self.user_agent.strip():
            raise InputValidationError("user_agent must be a non-empty string")
        norm_ua = self.user_agent.strip()
        if "\r" in norm_ua or "\n" in norm_ua:
            raise InputValidationError("user_agent must not contain newline characters")

        object.__setattr__(self, "base_url", norm_base)
        object.__setattr__(self, "api_key", norm_key)
        object.__setattr__(self, "sample_manifest_url", norm_sample)
        object.__setattr__(self, "checkout_base_url", norm_checkout)
        object.__setattr__(self, "timeout_s", timeout_val)
        object.__setattr__(self, "user_agent", norm_ua)

    @property
    def auth_mode(self) -> AuthMode:
        return "authenticated" if self.api_key is not None else "public_anonymous"

    @classmethod
    def from_env(
        cls,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        sample_manifest_url: str | None = None,
        checkout_base_url: str | None = None,
        timeout_s: float | None = None,
        user_agent: str | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> HyperL4Config:
        env = os.environ if environ is None else environ
        resolved_base = base_url if base_url is not None else (env.get("HYPERL4_BASE_URL") or DEFAULT_BASE_URL)
        resolved_key = api_key if api_key is not None else env.get("HYPERL4_API_KEY")
        resolved_sample = (
            sample_manifest_url
            if sample_manifest_url is not None
            else (
                env.get("HYPERL4_SAMPLE_MANIFEST_URL")
                or env.get("HYPERL4_SAMPLE_URL")
                or DEFAULT_SAMPLE_MANIFEST_URL
            )
        )
        resolved_checkout = (
            checkout_base_url
            if checkout_base_url is not None
            else (env.get("HYPERL4_CHECKOUT_URL") or DEFAULT_CHECKOUT_BASE_URL)
        )
        if timeout_s is not None:
            resolved_timeout = timeout_s
        else:
            raw_timeout = env.get("HYPERL4_TIMEOUT_S")
            if raw_timeout is None or not raw_timeout.strip():
                resolved_timeout = DEFAULT_TIMEOUT_S
            else:
                try:
                    resolved_timeout = float(raw_timeout)
                except ValueError as exc:
                    raise InputValidationError("HYPERL4_TIMEOUT_S must be a valid number") from exc

        resolved_ua = user_agent if user_agent is not None else DEFAULT_USER_AGENT
        return cls(
            base_url=resolved_base,
            api_key=resolved_key,
            sample_manifest_url=resolved_sample,
            checkout_base_url=resolved_checkout,
            timeout_s=resolved_timeout,
            user_agent=resolved_ua,
        )


@dataclass(frozen=True)
class ToolResult:
    data: dict[str, Any]
    is_error: bool = False

    def to_mcp_result(self) -> dict[str, Any]:
        return {
            "content": [
                {
                    "type": "text",
                    "text": json.dumps(self.data, separators=(",", ":"), ensure_ascii=False),
                }
            ],
            "structuredContent": self.data,
            "isError": self.is_error,
        }


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: Mapping[str, Any]
    handler: Callable[[Any, Mapping[str, Any]], ToolResult]
    read_only: bool = True
    destructive: bool = False
    idempotent: bool = True
    open_world: bool = True

    def to_mcp_tool(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": dict(self.input_schema),
            "annotations": {
                "readOnlyHint": self.read_only,
                "destructiveHint": self.destructive,
                "idempotentHint": self.idempotent,
                "openWorldHint": self.open_world,
            },
        }
