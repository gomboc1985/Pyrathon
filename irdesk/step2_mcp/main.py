"""
Step 2 — MCP Server
====================
The same three financial functions, now exposed as MCP tools.

Run:
    pip install -e ".[mcp]"
    python -m step2_mcp.main          # stdio transport (Claude Code / Claude Desktop)
    python -m step2_mcp.main --sse    # SSE transport   (browser / curl testable)

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
WHAT CHANGED FROM step1_rest/main.py?  (side-by-side diff summary)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  step1_rest/main.py                 step2_mcp/main.py
  ─────────────────────────────────  ────────────────────────────────────
  from fastapi import FastAPI         from mcp.server.fastmcp import FastMCP
  app = FastAPI(...)                  mcp = FastMCP(...)
  @app.post("/rates/convert")         @mcp.tool()
  @app.post("/curve/bootstrap")       @mcp.tool()
  @app.post("/swap/price")            @mcp.tool()
  schemas.py  (Pydantic models)       ← DELETED: FastMCP reads annotations
  HTTPException                       ← DELETED: exceptions propagate directly
  uvicorn.run(...)                    mcp.run()

The finance/ import lines are *identical* in both files.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
WHY DOES THIS MATTER?
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

REST:  The protocol is designed for humans and programmatic HTTP clients.
       An LLM using the REST API needs to be told: "call POST /curve/bootstrap
       with this JSON body, parse the response, then call POST /swap/price ...".
       That prompt engineering is custom per-service and brittle.

MCP:   The protocol is designed for LLM consumption from the ground up.
       - Tool names ("bootstrap_curve") are semantically meaningful
       - Docstrings become the tool description the LLM reads at discovery time
       - Type annotations generate the JSON schema automatically
       - The LLM can compose tools naturally: "I'll bootstrap the curve first,
         then pass the result to price_irs" — without being told to do so
       - Transport (stdio, SSE, HTTP) is abstracted away

The analogy: REST is to MCP as a REST API is to a Python library.
Both expose the same logic; MCP just removes the protocol ceremony so the
LLM can treat tools as first-class functions.
"""
import sys
from mcp.server.fastmcp import FastMCP

from finance.rates import convert_rate as _convert_rate
from finance.curve import bootstrap_curve as _bootstrap_curve, YieldCurve
from finance.swap import price_irs as _price_irs

mcp = FastMCP(
    "ir-desk",
    instructions=(
        "You are connected to an interest-rate mathematics toolkit. "
        "Typical workflow: call bootstrap_curve with deposit and swap market quotes "
        "to build a yield curve, then pass the result directly to price_irs. "
        "Use convert_rate for rate-convention arithmetic at any point."
    ),
)


# ── Tool 1: Rate conversion ───────────────────────────────────────────────────

@mcp.tool()
def convert_rate(
    rate: float,
    from_convention: str,
    to_convention: str,
    tenor: float = 1.0,
) -> dict:
    """
    Convert an interest rate between compounding conventions.

    Conventions
    -----------
    "simple"              : FV(T) = 1 + r*T
    "continuous"          : FV(T) = e^(r*T)
    "compound_annual"     : FV(T) = (1+r)^T
    "compound_semiannual" : FV(T) = (1+r/2)^(2T)
    "compound_quarterly"  : FV(T) = (1+r/4)^(4T)

    The `tenor` parameter (years) is required only when either convention
    is "simple", because the simple rate is inherently time-dependent.

    Example
    -------
    A 5.2% simple 3-month deposit rate converted to continuously compounded:
      convert_rate(0.052, "simple", "continuous", tenor=0.25)
      → {"output_rate": 0.05133...}
    """
    result = _convert_rate(rate, from_convention, to_convention, tenor)
    return {
        "input_rate":       rate,
        "from_convention":  from_convention,
        "to_convention":    to_convention,
        "tenor":            tenor,
        "output_rate":      result,
    }


# ── Tool 2: Curve bootstrapping ───────────────────────────────────────────────

@mcp.tool()
def bootstrap_curve(
    deposits: list[dict],
    swap_rates: list[dict],
) -> dict:
    """
    Bootstrap a continuously-compounded zero-coupon yield curve.

    Parameters
    ----------
    deposits : list of {"tenor_years": float, "rate": float}
        Short-end cash deposit quotes. Rate is in simple convention.
        Typical: 1D, 1W, 1M, 3M, 6M, 1Y
        Example: [{"tenor_years": 0.25, "rate": 0.052},
                  {"tenor_years": 0.5,  "rate": 0.054}]

    swap_rates : list of {"tenor_years": float, "par_rate": float,
                          "frequency": int}
        Par swap rates for the long end. `frequency` defaults to 2 (semi-annual).
        Example: [{"tenor_years": 2, "par_rate": 0.056},
                  {"tenor_years": 5, "par_rate": 0.058}]

    Returns
    -------
    A curve dict:  {"pillars": [{"tenor_years": T,
                                  "zero_rate": z,
                                  "discount_factor": P}, ...]}
    Pass this directly as the `curve` argument to price_irs.

    Note: instruments are bootstrapped in order of increasing tenor. Make
    sure deposit tenors do not overlap with swap tenors.
    """
    curve = _bootstrap_curve(deposits, swap_rates)
    return curve.to_dict()


# ── Tool 3: IRS pricing ───────────────────────────────────────────────────────

@mcp.tool()
def price_irs(
    curve: dict,
    notional: float,
    fixed_rate: float,
    tenor_years: float,
    pay_fixed: bool = True,
    frequency: int = 2,
) -> dict:
    """
    Price a vanilla fixed-for-floating interest rate swap.

    Parameters
    ----------
    curve        : yield curve dict from bootstrap_curve — pass it directly here.
    notional     : face value of the swap (e.g. 1_000_000).
    fixed_rate   : annual fixed coupon rate (e.g. 0.055 for 5.5%).
    tenor_years  : swap maturity in years (e.g. 5 for a 5-year swap).
    pay_fixed    : True  = payer swap  (you pay fixed, receive floating)
                   False = receiver swap (you receive fixed, pay floating)
    frequency    : coupon payments per year — default 2 (semi-annual).

    Returns
    -------
    npv             : net present value (positive = in-the-money for you)
    fixed_leg_pv    : present value of all fixed coupon payments
    floating_leg_pv : present value of the floating leg
    par_rate        : fixed rate that makes NPV = 0 given this curve
    dv01            : $ change in NPV per 1bp upward parallel curve shift
                      (negative for a payer swap — rising rates hurt the fixed payer)

    Quick interpretation
    --------------------
    npv > 0  → the swap has positive mark-to-market value for you
    par_rate > fixed_rate + ε → consider entering a receiver swap instead
    |dv01|   → duration risk in dollar terms per basis point
    """
    result = _price_irs(
        curve=YieldCurve.from_dict(curve),
        notional=notional,
        fixed_rate=fixed_rate,
        tenor_years=tenor_years,
        pay_fixed=pay_fixed,
        frequency=frequency,
    )
    return result


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    transport = "sse" if "--sse" in sys.argv else "stdio"
    port = 8001
    if transport == "sse":
        print(f"Starting MCP server on SSE transport — http://localhost:{port}/sse")
        mcp.run(transport="sse", port=port)
    else:
        mcp.run()   # stdio — expected by Claude Code / Claude Desktop
