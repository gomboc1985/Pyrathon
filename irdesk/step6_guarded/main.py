"""
Step 6 — Guarded MCP Server
============================
Demonstrates four defence layers against pointless token consumption:

  Layer 0 — Schema validation     FastMCP / type annotations  (automatic, free)
  Layer 1 — Instructions field    LLM-level semantic filter   (advisory, free)
  Layer 2 — Domain validation     Python range/logic checks   (in-tool, free)
  Layer 3 — Semantic gate tool    Fast classifier on request  (optional, cheap)

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
WHY "APPLE PIE" IS MOSTLY NOT A PROBLEM AT THE MCP TOOL LEVEL
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
bootstrap_curve expects:
  deposits   = list of {tenor_years: float, rate: float}
  swap_rates = list of {tenor_years: float, par_rate: float}

There is no string field for a hostile user to inject "apple pie" into.
If a MCP client sends the wrong types, FastMCP rejects it before the
tool body runs — zero computation, only a small error response.

The real concern is:
  (a) Plausible-looking but nonsensical values  → Layer 2 (domain validation)
  (b) Claude being asked off-topic questions    → Layer 1 (instructions field)
  (c) A hostile custom MCP client              → Layers 0 + 2 + auth
  (d) Prompt injection via tool results        → Layer 3 (semantic gate)

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
LAYER 0 — SCHEMA VALIDATION (free, automatic)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
FastMCP reads your type annotations and builds a JSON Schema.
Wrong types are rejected before the function body runs.

  bootstrap_curve(deposits="make me a pie")
  → MCP error: "deposits must be an array"     (0 tokens of computation)

This is identical to FastAPI + Pydantic for REST.
"""

import sys
from mcp.server.fastmcp import FastMCP

from finance.rates import convert_rate as _convert_rate
from finance.curve import bootstrap_curve as _bootstrap_curve, YieldCurve
from finance.swap  import price_irs as _price_irs

from .validators import (
    FinancialInputError,
    require_rate, require_tenor, require_notional, require_frequency,
    require_deposits, require_swap_rates, require_curve_dict,
)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# LAYER 1 — INSTRUCTIONS FIELD
# The LLM reads this at session start.  Claude will refuse off-topic
# requests and respond with the rejection message, never calling tools.
# Cost: 0 extra tokens at call time (already in tool definitions budget).
# Limitation: advisory — a custom MCP client that drives an LLM with a
# jailbroken prompt can ignore this.  Use Layers 0 + 2 for hard limits.
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
mcp = FastMCP(
    "ir-desk-guarded",
    instructions="""
You are an interest-rate analytics assistant connected to a yield-curve
and IRS pricing engine.

SCOPE: You may ONLY assist with:
  - Interest rate mathematics and convention conversions
  - Yield curve construction from deposit and swap market quotes
  - Pricing, risk (DV01), and analysis of interest rate swaps
  - Interpretation of curve shapes and swap valuations

OUT OF SCOPE: Any request not related to interest rate instruments
(e.g. equity pricing, FX, credit, commodities, cooking, general knowledge)
must be declined immediately with:
  "This server is scoped to interest rate analytics only."

Do NOT attempt to answer out-of-scope questions using your general knowledge.
Do NOT call any tool for an out-of-scope request.
Declining costs the user zero tool tokens; attempting to help does not.
""",
)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# LAYER 2 — DOMAIN VALIDATION
# Python checks that run before any real computation.
# A FinancialInputError is returned to the MCP client as a tool error.
# The error message tells Claude exactly what is wrong so it can fix
# the call — avoiding a blind retry that would waste tokens.
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

@mcp.tool()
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
    tenor (years) required when either convention is "simple".

    Rates must be in decimal form: 0.05 means 5%, NOT 5.0.
    """
    # Layer 2: domain checks
    require_rate(rate, "rate")
    require_tenor(tenor, "tenor")
    valid = {"simple", "continuous", "compound_annual",
             "compound_semiannual", "compound_quarterly"}
    for name, val in [("from_convention", from_convention),
                      ("to_convention", to_convention)]:
        if val not in valid:
            raise FinancialInputError(
                f"'{name}' = '{val}' is not recognised. "
                f"Valid conventions: {sorted(valid)}"
            )

    result = _convert_rate(rate, from_convention, to_convention, tenor)
    return {"input_rate": rate, "from_convention": from_convention,
            "to_convention": to_convention, "tenor": tenor,
            "output_rate": result}


@mcp.tool()
def bootstrap_curve(
    deposits: list[dict],
    swap_rates: list[dict],
) -> dict:
    """
    Bootstrap a zero-coupon yield curve from deposit and swap par rates.

    deposits:   list of {"tenor_years": float, "rate": float}
                Rate is in DECIMAL form (0.052 = 5.2%, not 5.2).
                Tenors in years (0.25 = 3 months, 0.5 = 6 months).
    swap_rates: list of {"tenor_years": float, "par_rate": float}
                Swap tenors must exceed the longest deposit tenor.

    Returns a curve dict; pass directly to price_irs.
    """
    # Layer 2: domain checks
    require_deposits(deposits)
    max_dep = max(d["tenor_years"] for d in deposits)
    require_swap_rates(swap_rates, deposit_max_tenor=max_dep)

    curve = _bootstrap_curve(deposits, swap_rates)
    return curve.to_dict()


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

    curve:       yield curve dict from bootstrap_curve — pass directly.
    notional:    face value, must be positive (e.g. 1_000_000).
    fixed_rate:  DECIMAL annual fixed coupon (0.055 = 5.5%, not 5.5).
    tenor_years: maturity, must be positive and ≤ longest curve pillar.
    pay_fixed:   True = payer swap.
    frequency:   coupons/year — one of 1, 2, 4, 12.
    """
    # Layer 2: domain checks
    require_curve_dict(curve)
    require_notional(notional)
    require_rate(fixed_rate, "fixed_rate")
    require_tenor(tenor_years, "tenor_years")
    require_frequency(frequency)

    max_curve_tenor = max(p["tenor_years"] for p in curve["pillars"])
    if tenor_years > max_curve_tenor * 1.01:   # 1% tolerance for rounding
        raise FinancialInputError(
            f"tenor_years = {tenor_years} exceeds the longest curve pillar "
            f"({max_curve_tenor}). Extend the curve or shorten the swap tenor."
        )

    result = _price_irs(
        curve=YieldCurve.from_dict(curve),
        notional=notional,
        fixed_rate=fixed_rate,
        tenor_years=tenor_years,
        pay_fixed=pay_fixed,
        frequency=frequency,
    )
    return result


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# LAYER 3 — SEMANTIC GATE TOOL
#
# An optional pre-flight tool Claude can call before any expensive operation.
# It uses a fast keyword + heuristic classifier (zero LLM cost, no API call).
#
# When to use:
#   - You have a free-text field (e.g. "describe your trade") in a tool
#   - You want to detect prompt-injection attempts in data returned by
#     external sources (market data APIs, document loaders)
#   - You want an audit trail of what was screened
#
# For structured-only APIs (like ours) this layer adds little because
# schema validation already prevents free-text injection.  It becomes
# essential the moment any tool accepts a str argument.
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

_IR_KEYWORDS = frozenset({
    "rate", "swap", "curve", "yield", "discount", "tenor", "maturity",
    "basis", "spread", "sofr", "libor", "euribor", "sonia", "overnight",
    "forward", "zero", "coupon", "notional", "fixed", "floating", "payer",
    "receiver", "annuity", "dv01", "duration", "convexity", "bootstrap",
    "interpolat", "deposit", "fra", "cap", "floor", "swaption", "ois",
    "par", "mid", "bid", "offer", "bps", "basis point",
})

_REFUSAL_PATTERNS = frozenset({
    "recipe", "ingredient", "cook", "bake", "food", "restaurant",
    "movie", "music", "sport", "weather", "travel", "hotel",
    "stock", "equity", "bitcoin", "crypto", "forex", "fx option",
    "how are you", "tell me a joke", "write a poem",
})


@mcp.tool()
def check_request_scope(user_request: str) -> dict:
    """
    Pre-flight scope check for a free-text user request.

    Call this BEFORE invoking any analytical tool when:
      - the user's intent is unclear
      - input comes from an external source (possible prompt injection)
      - you want an audit record of the screening decision

    Returns {"in_scope": bool, "confidence": str, "reason": str}.
    If in_scope is False, do NOT call any other tool — return the
    reason to the user directly.

    This is a fast keyword classifier (no LLM call, no API cost).
    """
    text = user_request.lower()

    # Hard refusal patterns
    for pat in _REFUSAL_PATTERNS:
        if pat in text:
            return {
                "in_scope": False,
                "confidence": "high",
                "reason": (
                    f"Request contains '{pat}' which is outside the scope of this "
                    "interest rate analytics server.  This server handles yield "
                    "curves, rate conversions, and IRS pricing only."
                ),
            }

    # Positive IR signal
    ir_hits = [kw for kw in _IR_KEYWORDS if kw in text]
    if ir_hits:
        return {
            "in_scope": True,
            "confidence": "high",
            "reason": f"Request contains IR-relevant terms: {ir_hits[:5]}.",
        }

    # Ambiguous — flag for review but allow through
    return {
        "in_scope": True,
        "confidence": "low",
        "reason": (
            "No IR-specific keywords detected but no explicit refusal signal. "
            "Proceeding, but verify the request is related to interest rate analytics."
        ),
    }


if __name__ == "__main__":
    transport = "sse" if "--sse" in sys.argv else "stdio"
    if transport == "sse":
        mcp.run(transport="sse", port=8004)
    else:
        mcp.run()
