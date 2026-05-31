# IR Desk — MCP Learning Exercise

A step-by-step exercise for understanding **Model Context Protocol (MCP)** servers.

We expose the same three interest-rate functions in two ways:
1. **Step 1** — classic HTTP REST API (FastAPI)
2. **Step 2** — MCP server (FastMCP)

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

### Run Step 2 — MCP Server

```bash
# stdio mode (what Claude Code and Claude Desktop use)
python -m step2_mcp.main

# SSE mode (easier to test from a terminal)
python -m step2_mcp.main --sse
# → listening on http://localhost:8001/sse
```

**Register with Claude Code** (add to `.claude/mcp_servers.json`):
```json
{
  "ir-desk": {
    "command": "python",
    "args": ["-m", "step2_mcp.main"],
    "cwd": "/path/to/irdesk"
  }
}
```
Once registered, Claude can call `bootstrap_curve`, `price_irs`, and
`convert_rate` directly — no URL, no JSON shape, no prompt engineering needed.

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
