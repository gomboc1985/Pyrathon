"""
Step 5 — Profiled MCP Server
=============================
This is step2_mcp/main.py with Level-1 token profiling added.

Diff from step2_mcp/main.py:
  + from profiling.mcp_profiler import SessionProfiler
  + profiler = SessionProfiler()
  + @profiler.track on each tool
  + mcp.add_tool(profiler.stats_tool())   ← new tool Claude can call

That is the entire change.  Four lines.  The financial logic is untouched.
"""
import sys
from mcp.server.fastmcp import FastMCP

from finance.rates import convert_rate as _convert_rate
from finance.curve import bootstrap_curve as _bootstrap_curve, YieldCurve
from finance.swap  import price_irs as _price_irs
from profiling.mcp_profiler import SessionProfiler            # ← new

mcp      = FastMCP("ir-desk-profiled")
profiler = SessionProfiler()                                  # ← new


@mcp.tool()
@profiler.track                                               # ← new
def convert_rate(
    rate: float,
    from_convention: str,
    to_convention: str,
    tenor: float = 1.0,
) -> dict:
    """
    Convert an interest rate between compounding conventions.

    Conventions: simple, continuous, compound_annual,
    compound_semiannual, compound_quarterly.
    tenor (years) required when either side is "simple".
    """
    result = _convert_rate(rate, from_convention, to_convention, tenor)
    return {"input_rate": rate, "from_convention": from_convention,
            "to_convention": to_convention, "tenor": tenor, "output_rate": result}


@mcp.tool()
@profiler.track                                               # ← new
def bootstrap_curve(
    deposits: list[dict],
    swap_rates: list[dict],
) -> dict:
    """
    Bootstrap a zero-coupon yield curve from deposit and swap par rates.

    deposits:   list of {"tenor_years": float, "rate": float}
    swap_rates: list of {"tenor_years": float, "par_rate": float, "frequency": int}

    Returns a curve dict; pass directly to price_irs.
    """
    curve = _bootstrap_curve(deposits, swap_rates)
    return curve.to_dict()


@mcp.tool()
@profiler.track                                               # ← new
def price_irs(
    curve: dict,
    notional: float,
    fixed_rate: float,
    tenor_years: float,
    pay_fixed: bool = True,
    frequency: int = 2,
) -> dict:
    """
    Price a vanilla fixed-for-floating IRS.

    curve:       yield curve dict from bootstrap_curve — pass directly here.
    notional:    face value (e.g. 1_000_000).
    fixed_rate:  annual fixed coupon rate (e.g. 0.055 for 5.5%).
    tenor_years: maturity in years.
    pay_fixed:   True = payer swap (pay fixed, receive floating).
    frequency:   coupons per year (default 2 = semi-annual).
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


# ── Self-reporting stats tool ─────────────────────────────────────────────────
# Claude can call this to report its own token consumption mid-session.
mcp.add_tool(profiler.stats_tool())                           # ← new


if __name__ == "__main__":
    transport = "sse" if "--sse" in sys.argv else "stdio"
    if transport == "sse":
        mcp.run(transport="sse", port=8003)
    else:
        mcp.run()
