# hyperl4-mcp

<!-- mcp-name: com.liquidationwall/hyperl4-mcp -->

Zero-dependency Python 3.10+ MCP stdio server and client for Hyperliquid L4 microstructure, liquidation walls, TP/SL maps, Lean 4 formal verification receipts, and Cloudflare R2 historical samples from [liquidationwall.com](https://liquidationwall.com).

The package uses only the Python standard library. It starts without an API key in anonymous mode and upgrades to real-time streams when `HYPERL4_API_KEY` is set.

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

All 6 tools are read-only (`readOnlyHint: true`, `destructiveHint: false`, `idempotentHint: true`). The client blocks any upstream response that contains a 40-hex `0x` EVM address.

| Tool | Anonymous mode (no API key) | Authenticated mode (`HYPERL4_API_KEY`) |
| --- | --- | --- |
| `get_catalog` | Reads `GET /api/v1/catalog` and includes configured sample manifest URL if omitted by server. | Same as anonymous mode. |
| `get_audit_proof` | Combines `GET /api/v1/verify` and `GET /api/health`. | Same as anonymous mode. |
| `get_historical_sample` | Reads the R2 `hyperl4.sample_pack.v1` manifest, or returns `sample_not_yet_published` if unreachable. | Same as anonymous mode. |
| `list_markets` | Builds a deduplicated market list from `/api/v1/catalog`, separating `live` and `upcoming_jeffly_cutover`. | Calls `POST /api/v1/mcp` for live mark price, `+-2%` walls, and ingest lag. |
| `get_wall_snapshot` | `source="sample"` reads R2 preview checkpoints tagged `HISTORICAL_SAMPLE_R2`. `source="live"` returns `api_key_required_for_live_stream`. | `source="live"` calls `POST /api/v1/mcp`. `source="sample"` reads R2 preview checkpoints. |
| `get_liquidity_gravity` | `source="sample"` reads precomputed 200 bps gravity tagged `HISTORICAL_SAMPLE_R2`. `source="live"` returns `api_key_required_for_live_stream`. | `source="live"` calls `POST /api/v1/mcp` for arbitrary `band_bps` in `1..5000`. |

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
