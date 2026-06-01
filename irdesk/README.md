# IR Desk — MCP Learning Exercise

A step-by-step exercise for understanding **Model Context Protocol (MCP)** servers.

We expose the same three interest-rate functions in four ways:
1. **Step 1** — classic HTTP REST API (FastAPI)
2. **Step 2** — MCP server (FastMCP) — direct library access
3. **Step 3** — MCP server wrapping the deployed REST API via HTTP
4. **Step 4** — MCP auto-generated from FastAPI's OpenAPI spec (2-line upgrade)

The *business logic never changes*. Only the protocol layer does.

---

## What is MCP?

MCP (Model Context Protocol) is an open standard that lets LLMs call external
tools the same way a Python programmer calls a library function.

| Dimension          | REST API                              | MCP Server                           |
|--------------------|---------------------------------------|--------------------------------------|
| Primary consumer   | Human or HTTP client                  | LLM (or any MCP client)              |
| Schema discovery   | OpenAPI spec / docs                   | Built-in — LLM reads at connect time |
| Schema source      | Separate Pydantic models file         | Python type annotations + docstrings |
| Calling convention | `POST /curve/bootstrap` + JSON body   | `bootstrap_curve({...})`             |
| Error propagation  | HTTP status codes + JSON detail       | Exception message                    |
| Transport          | HTTP only                             | stdio, SSE, HTTP-SSE (pluggable)     |
| Composition        | Requires explicit orchestration       | LLM composes tools naturally         |

The key insight: **with MCP the LLM treats tools as first-class functions**,
not as remote HTTP endpoints it needs to be coached to call.

---

## Repository layout

```
irdesk/
├── pyproject.toml          ← packaging; pip install -e ".[rest]" or ".[mcp]"
│
├── finance/                ← SHARED pure-Python financial library (no deps)
│   ├── rates.py            ·  rate convention conversion
│   ├── curve.py            ·  yield curve bootstrapping
│   └── swap.py             ·  IRS pricing + DV01
│
├── step1_rest/             ← Step 1: FastAPI REST server
│   ├── schemas.py          ·  Pydantic request/response models
│   └── main.py             ·  three POST endpoints
│
└── step2_mcp/              ← Step 2: MCP server (FastMCP)
    └── main.py             ·  three @mcp.tool() functions
                              (schemas.py is GONE — see why below)
```

---

## The three financial tools

### `convert_rate`
Convert a rate between compounding conventions:
`simple`, `continuous`, `compound_annual`, `compound_semiannual`, `compound_quarterly`.

```
5.2% simple 3-month rate → continuously compounded
  input : rate=0.052, from="simple", to="continuous", tenor=0.25
  output: 0.05133 (≈ 5.13%)
```

### `bootstrap_curve`
Build a zero-coupon yield curve from market quotes using the classic
iterative bootstrap:
- **Deposits** (short end) → discount factors via `P = 1/(1 + r·T)`
- **Par swaps** (long end) → iterative strip: `P(0,Tₙ) = (1 − S·Σ Δ·P(0,tᵢ)) / (1 + S·Δ)`

Interpolation: piecewise-constant instantaneous forward rates (linear on log-df).

### `price_irs`
Price a vanilla fixed-for-floating interest rate swap:
- **Fixed leg PV** = N · S · Σ Δ · P(0,tᵢ)
- **Floating leg PV** = N · (1 − P(0,T))  ← the no-arbitrage replication result
- **Par rate** = (1 − P(0,T)) / annuity
- **DV01** = ΔNPV per 1bp parallel shift (finite difference)

---

## Quickstart

### Install

```bash
cd irdesk

# Step 1 only
pip install -e ".[rest]"

# Step 2 only
pip install -e ".[mcp]"

# Everything (for development)
pip install -e ".[dev]"
```

### Run Step 1 — REST API

```bash
uvicorn step1_rest.main:app --reload
# → http://localhost:8000/docs   (Swagger UI with live try-it-out)
```

**Example: bootstrap a curve**
```bash
curl -s -X POST http://localhost:8000/curve/bootstrap \
  -H "Content-Type: application/json" \
  -d '{
    "deposits": [
      {"tenor_years": 0.25, "rate": 0.052},
      {"tenor_years": 0.5,  "rate": 0.054},
      {"tenor_years": 1.0,  "rate": 0.055}
    ],
    "swap_rates": [
      {"tenor_years": 2, "par_rate": 0.056},
      {"tenor_years": 5, "par_rate": 0.058}
    ]
  }' | python -m json.tool
```

**Example: price a 5-year payer swap**
```bash
curl -s -X POST http://localhost:8000/swap/price \
  -H "Content-Type: application/json" \
  -d '{
    "deposits":   [{"tenor_years": 0.25, "rate": 0.052},
                   {"tenor_years": 0.5,  "rate": 0.054},
                   {"tenor_years": 1.0,  "rate": 0.055}],
    "swap_rates": [{"tenor_years": 2, "par_rate": 0.056},
                   {"tenor_years": 5, "par_rate": 0.058}],
    "notional":    1000000,
    "fixed_rate":  0.057,
    "tenor_years": 5,
    "pay_fixed":   true
  }' | python -m json.tool
```

### Run Step 2 — MCP Server (direct library)

```bash
# stdio mode (what Claude Code and Claude Desktop use)
python -m step2_mcp.main

# SSE mode (easier to test from a terminal)
python -m step2_mcp.main --sse
# → listening on http://localhost:8001/sse
```

**Register with Claude Code** (`.claude/mcp_servers.json`):
```json
{
  "ir-desk": {
    "command": "python",
    "args": ["-m", "step2_mcp.main"],
    "cwd": "/path/to/irdesk"
  }
}
```

### Run Step 3 — MCP over REST (legacy adapter)

```bash
# The REST server must already be running on :8000
uvicorn step1_rest.main:app --port 8000 &

# The MCP adapter wraps it
python -m step3_mcp_over_rest.main         # stdio
python -m step3_mcp_over_rest.main --sse   # SSE on :8002
```

**Register the remote REST server with Claude** (no subprocess — just a URL):
```json
{
  "ir-desk": { "url": "http://ir-desk.company.com:8002/sse" }
}
```

### Run Step 4 — Auto-generation via fastapi-mcp

```bash
pip install fastapi-mcp
uvicorn step4_fastapi_mcp.main:app --port 8000
# MCP endpoint auto-mounted at http://localhost:8000/mcp
```

**Register**:
```json
{
  "ir-desk": { "url": "http://localhost:8000/mcp" }
}
```

---

## The core lesson: reading the diff

Run this to see every line that changed between the two steps:

```bash
diff step1_rest/main.py step2_mcp/main.py
```

What you will see:

| Deleted (REST)                          | Added (MCP)                          |
|-----------------------------------------|--------------------------------------|
| `from fastapi import FastAPI`           | `from mcp.server.fastmcp import FastMCP` |
| `app = FastAPI(...)`                    | `mcp = FastMCP(...)`                 |
| `@app.post("/rates/convert", ...)`      | `@mcp.tool()`                        |
| `raise HTTPException(422, ...)`         | *(just let the exception propagate)* |
| `uvicorn.run(...)`                      | `mcp.run()`                          |
| `schemas.py` *(whole file)*             | *(deleted — annotations are enough)* |

The `finance/` imports are **byte-for-byte identical** in both files.
The financial logic is untouched. Only the protocol wrapper changed.

---

## Making a legacy REST API AI-compatible

Three strategies, roughly in order of effort vs. control:

### Strategy 1 — Manual HTTP wrapper (`step3_mcp_over_rest/`)

Write an MCP server whose tools call the REST API via `httpx`. Nothing
changes on the deployed server. Works for any HTTP API in any language.

```
Claude → MCP protocol → step3_mcp_over_rest/main.py → HTTP → deployed server
```

**When to use**: you don't own the server code; or you want to reshape
the API surface for better LLM ergonomics (see the impedance-mismatch
discussion in `step3_mcp_over_rest/main.py`).

### Strategy 2 — Auto-generation via fastapi-mcp (`step4_fastapi_mcp/`)

If the server is FastAPI, two lines mount an MCP SSE endpoint alongside
the existing REST routes. FastAPI already generates an OpenAPI spec;
`fastapi-mcp` turns each operation into an MCP tool automatically.

```python
from fastapi_mcp import FastApiMCP
FastApiMCP(app).mount()   # adds GET /mcp to the running app
```

**Limitation**: tool names are path-derived (`curve_bootstrap` not
`bootstrap_curve`), descriptions are REST-doc terse, and the LLM gets
no composition hints. Good for large APIs where manual wrapping is
impractical; invest in docstring quality to compensate.

### Strategy 3 — Generic OpenAPI-to-MCP proxy

Community tools (e.g. `openapi-mcp-server`) fetch any `/openapi.json`
and produce an MCP server. Language-agnostic. Same limitations as
strategy 2 on description quality.

---

### The impedance mismatch problem

REST APIs are typically designed **stateless per-request**: every call
supplies all context it needs (deposits + swap_rates + notional...).
MCP tools are designed for **composition**: `bootstrap_curve` returns a
curve object that flows directly into `price_irs`.

When wrapping a stateless REST API manually (Strategy 1), you must
decide which interface to expose:

| Option | Tool interface | Consequence |
|--------|---------------|-------------|
| Mirror REST | `price_irs(deposits, swap_rates, notional, ...)` | Claude re-supplies market data every time; no composition |
| Reshape for MCP | `price_irs(curve, notional, ...)` | Natural composition; adapter bridges the mismatch internally |

`step3_mcp_over_rest/main.py` implements the reshape option: it accepts
a pre-built curve dict and reconstructs simple-rate quotes from the
discount factors before posting to `/swap/price`. The mismatch is hidden
from Claude inside the adapter.

---

## Going further

- **Add resources**: MCP servers can expose *resources* (read-only data like
  a live market-data feed) alongside tools. Try adding a `@mcp.resource()`
  that serves a pre-built curve for a standard date.

- **Add prompts**: `@mcp.prompt()` lets the server inject reusable prompt
  templates — e.g. a standard "analyse this swap book" prompt that already
  knows to call `bootstrap_curve` first.

- **Multi-server composition**: Claude can connect to several MCP servers
  simultaneously. Try adding a second server that fetches live SOFR quotes
  and passes them to this server's `bootstrap_curve`.

- **Production concerns**: day-count conventions (ACT/360, ACT/365, 30/360),
  business-day adjustments, stub periods, and a multi-curve framework
  (OIS discounting vs. IBOR projection) are the main gaps between this
  exercise and a production interest-rate desk.
