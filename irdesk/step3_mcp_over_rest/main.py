"""
Step 3 — MCP over REST  (the legacy adapter pattern)
=====================================================
Scenario: the IR desk REST API is already deployed.
You have NO access to its source code — only its HTTP documentation.
You want Claude to call it.

Architecture
------------
    Claude (MCP client)
          │
          │  MCP protocol (stdio or SSE)
          ▼
    step3_mcp_over_rest/main.py        ← THIS FILE: the adapter
          │
          │  HTTP POST
          ▼
    step1_rest/main.py  :8000          ← the deployed server, untouched

Nothing changes on the deployed server.  You ship a new, thin process
that sits between Claude and it.  This pattern works for any HTTP API
regardless of the server language or framework.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
WHAT IS DIFFERENT FROM step2_mcp/main.py?
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  step2_mcp/main.py           step3_mcp_over_rest/main.py
  ─────────────────────────   ──────────────────────────────────────
  from finance.* import …     (no finance imports — no source needed)
  result = _bootstrap_curve() async with httpx.AsyncClient() as c:
                                  r = await c.post(REST_BASE + "/...")
                                  return r.json()

The tool *names*, *docstrings*, and *type signatures* are identical.
Claude cannot tell the difference.  The transport to the analytical
engine is the only thing that changed.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
THE IMPEDANCE MISMATCH PROBLEM  (an honest caveat)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

In step2_mcp, price_irs accepts a `curve: dict` — the direct output of
bootstrap_curve.  Claude naturally chains the two calls.

The REST /swap/price endpoint does NOT accept a pre-built curve; it
takes raw market quotes and bootstraps internally.  This means two
design options when wrapping:

  Option A (used here): keep the same tool interface as step2_mcp.
    price_irs accepts `curve: dict` and we reconstruct market quotes
    from the curve's discount factors to feed the REST endpoint.
    → Claude's workflow is unchanged; the mismatch is hidden inside
      the adapter.

  Option B: mirror the REST interface literally.
    price_irs accepts deposits + swap_rates (no curve chaining).
    → Simpler adapter code; but Claude must re-supply market data
      on every call, losing the ability to compose tools naturally.

Option A is shown below.  It demonstrates a key point: a manual
adapter lets you RESHAPE the API surface for better LLM ergonomics,
even when the underlying REST API was not designed for composition.
"""
import sys
import httpx
from mcp.server.fastmcp import FastMCP

REST_BASE = "http://localhost:8000"   # override via env var in production

mcp = FastMCP(
    "ir-desk-proxy",
    instructions=(
        "You are connected to the IR desk analytics engine via a REST adapter. "
        "Call bootstrap_curve first to build the yield curve, then pass its "
        "output directly to price_irs.  Use convert_rate for convention math."
    ),
)


# ── Tool 1: rate conversion ───────────────────────────────────────────────────

@mcp.tool()
async def convert_rate(
    rate: float,
    from_convention: str,
    to_convention: str,
    tenor: float = 1.0,
) -> dict:
    """
    Convert an interest rate between compounding conventions.

    Conventions: simple, continuous, compound_annual,
    compound_semiannual, compound_quarterly.
    tenor (years) is required when either side is "simple".
    """
    async with httpx.AsyncClient() as client:
        r = await client.post(
            f"{REST_BASE}/rates/convert",
            json={
                "rate":             rate,
                "from_convention":  from_convention,
                "to_convention":    to_convention,
                "tenor":            tenor,
            },
        )
        r.raise_for_status()
        return r.json()


# ── Tool 2: curve bootstrap ───────────────────────────────────────────────────

@mcp.tool()
async def bootstrap_curve(
    deposits: list[dict],
    swap_rates: list[dict],
) -> dict:
    """
    Bootstrap a zero-coupon yield curve from deposit and swap par rates.

    deposits:   list of {"tenor_years": float, "rate": float}
    swap_rates: list of {"tenor_years": float, "par_rate": float, "frequency": int}

    Returns a curve dict with a "pillars" list.
    Pass this directly to price_irs as the `curve` argument.
    """
    async with httpx.AsyncClient() as client:
        r = await client.post(
            f"{REST_BASE}/curve/bootstrap",
            json={"deposits": deposits, "swap_rates": swap_rates},
        )
        r.raise_for_status()
        return r.json()


# ── Tool 3: IRS pricing ───────────────────────────────────────────────────────

@mcp.tool()
async def price_irs(
    curve: dict,
    notional: float,
    fixed_rate: float,
    tenor_years: float,
    pay_fixed: bool = True,
    frequency: int = 2,
) -> dict:
    """
    Price a vanilla fixed-for-floating IRS.

    curve:       yield curve dict from bootstrap_curve — pass it directly here.
    notional:    face value (e.g. 1_000_000).
    fixed_rate:  annual fixed coupon rate (e.g. 0.055 for 5.5%).
    tenor_years: maturity in years.
    pay_fixed:   True = payer (pay fixed, receive float).
    frequency:   coupons per year (default 2 = semi-annual).

    Returns npv, fixed_leg_pv, floating_leg_pv, par_rate, dv01.
    """
    # The REST /swap/price endpoint takes raw market quotes, not a pre-built
    # curve.  We reconstruct simple deposit quotes from the curve pillars:
    #   P(0,T) = 1 / (1 + r_simple * T)  →  r_simple = (1/P - 1) / T
    # This is the Option-A impedance bridge described at the top of this file.
    deposits_from_curve = [
        {
            "tenor_years": p["tenor_years"],
            "rate": (1.0 / p["discount_factor"] - 1.0) / p["tenor_years"],
        }
        for p in curve["pillars"]
    ]

    async with httpx.AsyncClient() as client:
        r = await client.post(
            f"{REST_BASE}/swap/price",
            json={
                "deposits":    deposits_from_curve,
                "swap_rates":  [],          # already embedded in the deposit DFs
                "notional":    notional,
                "fixed_rate":  fixed_rate,
                "tenor_years": tenor_years,
                "pay_fixed":   pay_fixed,
                "frequency":   frequency,
            },
        )
        r.raise_for_status()
        return r.json()


if __name__ == "__main__":
    transport = "sse" if "--sse" in sys.argv else "stdio"
    if transport == "sse":
        print(f"Starting MCP proxy on SSE — http://localhost:8002/sse")
        mcp.run(transport="sse", port=8002)
    else:
        mcp.run()
