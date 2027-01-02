# hyperl4-mcp

<!-- mcp-name: com.liquidationwall/hyperl4-mcp -->

[![0xdanlan/hyperl4-mcp MCP server](https://glama.ai/mcp/servers/0xdanlan/hyperl4-mcp/badges/score.svg)](https://glama.ai/mcp/servers/0xdanlan/hyperl4-mcp)
[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-0xdanlan-hyperl4-mcp-e95c7406/badge.svg)](https://www.tensorblock.co/mcp/servers/github-0xdanlan-hyperl4-mcp-e95c7406)


Zero-dependency Python 3.10+ MCP stdio server and client for Hyperliquid L4 microstructure, liquidation walls, TP/SL maps, Lean 4 formal verification receipts, and Cloudflare R2 historical samples from [liquidationwall.com](https://liquidationwall.com).

The package uses only the Python standard library. It starts without an API key in anonymous mode and upgrades to real-time streams when `HYPERL4_API_KEY` is set.

## Glama MCP directory

View `hyperl4-mcp` on the [Glama MCP server directory](https://glama.ai/mcp/servers/0xdanlan/hyperl4-mcp) before installing to:

- browse the server's tools and check its quality score
- test the server online using [MCP Inspector](https://glama.ai/mcp/inspector)

## Quick start

Run directly with `uvx`:

```bash
uvx hyperl4-mcp --check
```

Install with `pip`:

```bash
pip install hyperl4-mcp
hyperl4-mcp --check
```

Run the MCP stdio server:

```bash
hyperl4-mcp
```

CLI flags override environment variables:

- `--base-url` overrides `HYPERL4_BASE_URL` (default `https://liquidationwall.com`).
- `--api-key` overrides `HYPERL4_API_KEY`.
- `--sample-url` overrides `HYPERL4_SAMPLE_MANIFEST_URL` (default `https://samples.liquidationwall.com/latest/manifest.json`).
- `--checkout-url` overrides `HYPERL4_CHECKOUT_URL` (default `https://pay.liquidationwall.com`).
- `--timeout` overrides `HYPERL4_TIMEOUT_S` (default `15.0`).
- `--check` verifies `/api/v1/catalog`, `/api/v1/verify`, `/api/health`, and the sample manifest, then exits.

## Client configuration

### Claude Desktop

Add this entry to `claude_desktop_config.json`. Omit `env` for anonymous mode, or include `HYPERL4_API_KEY` for live streams.

```json
{
  "mcpServers": {
    "hyperl4": {
      "command": "uvx",
      "args": ["hyperl4-mcp"],
      "env": {
        "HYPERL4_API_KEY": "hl_beta_your_key_optional"
      }
    }
  }
}
```

### Cursor

Add this entry to `.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "hyperl4": {
      "command": "uvx",
      "args": ["hyperl4-mcp"]
    }
  }
}
```

## Tool matrix

The 6 data and audit tools plus `check_usdc_order` are read-only (`readOnlyHint: true`, `destructiveHint: false`, `idempotentHint: true`). `create_usdc_order` creates a checkout order (`readOnlyHint: false`, `destructiveHint: false`, `idempotentHint: false`). All non-checkout endpoints block any response containing a 40-hex `0x` EVM address. Checkout endpoints never receive `HYPERL4_API_KEY`; `create_usdc_order` returns `pay_address` once (allowlisted with `token_contract` and `sender_address`), while `check_usdc_order` omits `pay_address` and allows only `sender_address`.

| Tool | Anonymous mode (no API key) | Authenticated mode (`HYPERL4_API_KEY`) |
| --- | --- | --- |
| `get_catalog` | Reads `GET /api/v1/catalog` and includes configured sample manifest URL if omitted by server. | Same as anonymous mode. |
| `get_audit_proof` | Combines `GET /api/v1/verify` and `GET /api/health`. | Same as anonymous mode. |
| `get_historical_sample` | Reads the R2 `hyperl4.sample_pack.v1` manifest, or returns `sample_not_yet_published` if unreachable. | Same as anonymous mode. |
| `list_markets` | Builds a deduplicated market list from `/api/v1/catalog`, separating `live` and `upcoming_jeffly_cutover`. | Calls `POST /api/v1/mcp` for live mark price, `+-2%` walls, and ingest lag. |
| `get_wall_snapshot` | `source="sample"` reads R2 preview checkpoints tagged `HISTORICAL_SAMPLE_R2`. `source="live"` returns `api_key_required_for_live_stream`. | `source="live"` calls `POST /api/v1/mcp`. `source="sample"` reads R2 preview checkpoints. |
| `get_liquidity_gravity` | `source="sample"` reads precomputed 200 bps gravity tagged `HISTORICAL_SAMPLE_R2`. `source="live"` returns `api_key_required_for_live_stream`. | `source="live"` calls `POST /api/v1/mcp` for arbitrary `band_bps` in `1..5000`. |
| `create_usdc_order` | Calls `POST /api/v1/orders` on `HYPERL4_CHECKOUT_URL` to quote a self-serve USDC pass (`btc_xau_7d` or `btc_xau_30d`) on `arbitrum` or `hyperliquid`. | Same (never sends `HYPERL4_API_KEY`). |
| `check_usdc_order` | Calls `POST /api/v1/orders/{order_id}/verify` with `X-Claim-Secret` and optional `tx_hash`. Returns `pending`, `paid` (with minted `hl_pay_*` API key), or `expired`. | Same (never sends `HYPERL4_API_KEY`). |

## Self-serve USDC checkout

Mint a live BTC + `xyz:GOLD` API key (`hl_pay_*`) directly with USDC on **Arbitrum One** (`arbitrum`) or **Hyperliquid L1** (`hyperliquid`), with no email or manual onboarding:

| Plan | Coverage & Quota | List Price | Quoted Order Amount (Exact Match) |
| --- | --- | --- | --- |
| `btc_xau_7d` | Live BTC + `xyz:GOLD` L4 (7 days, 1 WS, 120 rpm) | $19 USDC | $18.9901 - $18.9999 USDC |
| `btc_xau_30d` | Live BTC + `xyz:GOLD` L4 (30 days, 1 WS, 120 rpm) | $49 USDC | $48.9901 - $48.9999 USDC |

Each order applies a unique `$0.0001-$0.0099` micro-discount off the list price (you never pay above list price) so concurrent orders are attributed cleanly without wallet signatures. Always send the exact quoted `amount_usdc`.

Use either flow:

- **Web checkout**: open [https://pay.liquidationwall.com](https://pay.liquidationwall.com), pick a plan and rail, send the exact quoted `amount_usdc`, and copy your minted key.
- **MCP / agent checkout**:
  1. Call `create_usdc_order(plan="btc_xau_7d", rail="arbitrum")` (or `rail="hyperliquid"`, optional `sender_address`). Save `order_id`, `claim_secret`, `amount_usdc`, and `pay_address` (`pay_address` is returned only on order creation).
  2. Transfer the exact `amount_usdc` to `pay_address` on the selected rail before `expires_at_utc`.
  3. Call `check_usdc_order(order_id=..., claim_secret=..., tx_hash=...)` until `status` is `"paid"`, then set `HYPERL4_API_KEY` to the returned `api_key`.

## Free historical sample

Public 1-hour historical sample packs are published on Cloudflare R2 with zero egress cost at:

```text
https://samples.liquidationwall.com/latest/manifest.json
```

Sample responses never masquerade as live data. Every sample snapshot and gravity response carries `data_origin: "HISTORICAL_SAMPLE_R2"`, `checkpoint_utc`, and `source_utc`. If the manifest is not yet published, `get_historical_sample` returns `status: "sample_not_yet_published"` without fabricating URLs.

## Plans and pricing

Live catalog pricing anchors from `/api/v1/catalog`:

| Pack | Coverage | Price |
| --- | --- | --- |
| Pack A (`pack_a_crypto`) | 10 core Hyperliquid crypto perpetuals | $99/mo |
| Pack B (`pack_b_ai_equities`) | 15 `xyz` HIP-3 US equity, index, and macro perpetuals | $149/mo |
| Pack A+B (`pack_ab_bundle`) | All 25 Pack A and Pack B pairs | $199/mo |
| Pack C (`pack_c_custom`) | 1 to 20 client-selected Perp or HIP-3 long-tail pairs | $299+/mo |
| Pack D (`pack_d_enterprise`) | Full 500+ pairs (371+ active perps plus spot) and Tokyo co-location | $799 to $1,999/mo |

Contact `beta@liquidationwall.com` for scoped invite keys or custom packs.

## Lean 4 formal verification

HyperL4 verifies bucket conservation, attribution, causality visibility, and outage contracts in Lean 4 (`leanprover/lean4:v4.36.0`). Live verification receipts report 57 kernel-verified theorems, 0 `sorry`, and 0 custom axioms alongside live `.rmp` reconciliation metrics (`book_diff_errors`). Inspect both live at `https://liquidationwall.com/api/v1/verify` or via the `get_audit_proof` tool.

## Python client

```python
from hyperl4_mcp import HyperL4Client, HyperL4Config

client = HyperL4Client(HyperL4Config.from_env())
proof = client.get_audit_proof()
print(proof["formal_spec"]["verification_status"], proof["formal_spec"]["theorem_count"])

sample_gravity = client.get_liquidity_gravity("BTC", source="sample")
print(sample_gravity)
```
