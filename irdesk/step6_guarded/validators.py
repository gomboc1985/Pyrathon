"""
Financial domain validators — Layer 2 guards.

These run synchronously inside each tool, before any computation.
Cost: microseconds of Python, zero tokens.

Design principle: fail fast, fail clearly.
  - A good error message tells Claude exactly how to fix the input.
  - A bad error message ("invalid input") causes a retry with the same bad data.
"""

from __future__ import annotations


class FinancialInputError(ValueError):
    """
    Raised when a tool receives a value that is syntactically valid
    (passes type-checking) but financially implausible or logically inconsistent.

    FastMCP will catch this and return it to the MCP client as a tool error,
    costing only the tokens needed to describe the error — no computation done.
    """


# ── Scalar validators ─────────────────────────────────────────────────────────

def require_rate(value: float, name: str,
                 lo: float = -0.20, hi: float = 0.50) -> None:
    """
    Rates should be in decimal form in [-20%, +50%].
    Catches the common mistake of passing 5.2 instead of 0.052.
    """
    if not (lo <= value <= hi):
        hint = ""
        if value > 1.0:
            hint = f"  Did you mean {value / 100:.4f} (i.e. {value:.2f}%)?"
        raise FinancialInputError(
            f"'{name}' = {value} is outside plausible rate range "
            f"[{lo:.0%}, {hi:.0%}].{hint}"
        )


def require_tenor(value: float, name: str,
                  lo: float = 1 / 365, hi: float = 100.0) -> None:
    """Tenors must be positive and ≤ 100 years."""
    if not (lo <= value <= hi):
        raise FinancialInputError(
            f"'{name}' = {value:.6f} years is implausible "
            f"(expected {lo:.4f}–{hi:.0f} years)."
        )


def require_notional(value: float, name: str = "notional") -> None:
    """Notional must be strictly positive."""
    if value <= 0:
        raise FinancialInputError(
            f"'{name}' = {value} must be a positive number."
        )


def require_frequency(value: int, name: str = "frequency") -> None:
    """Payment frequency must be one of the standard values."""
    valid = {1, 2, 4, 12}
    if value not in valid:
        raise FinancialInputError(
            f"'{name}' = {value} is not a standard coupon frequency. "
            f"Use one of {sorted(valid)} (annual/semi-annual/quarterly/monthly)."
        )


# ── Collection validators ─────────────────────────────────────────────────────

def require_deposits(deposits: list[dict]) -> None:
    """Validate a list of deposit quotes."""
    if not deposits:
        raise FinancialInputError(
            "deposits list is empty. Provide at least one cash-deposit quote "
            "to anchor the short end of the curve."
        )
    tenors_seen: list[float] = []
    for i, d in enumerate(deposits):
        for key in ("tenor_years", "rate"):
            if key not in d:
                raise FinancialInputError(
                    f"deposits[{i}] is missing required key '{key}'. "
                    f"Expected format: {{\"tenor_years\": float, \"rate\": float}}. "
                    f"Got: {d}"
                )
        require_tenor(d["tenor_years"], f"deposits[{i}].tenor_years")
        require_rate(d["rate"],         f"deposits[{i}].rate")
        tenors_seen.append(d["tenor_years"])

    if tenors_seen != sorted(tenors_seen):
        raise FinancialInputError(
            "Deposit tenors must be in strictly ascending order. "
            f"Got: {tenors_seen}"
        )
    if len(set(tenors_seen)) != len(tenors_seen):
        raise FinancialInputError(
            f"Duplicate deposit tenors found: {tenors_seen}. "
            "Each tenor must appear only once."
        )


def require_swap_rates(swap_rates: list[dict],
                       deposit_max_tenor: float = 0.0) -> None:
    """Validate a list of par swap quotes."""
    tenors_seen: list[float] = []
    for i, s in enumerate(swap_rates):
        for key in ("tenor_years", "par_rate"):
            if key not in s:
                raise FinancialInputError(
                    f"swap_rates[{i}] is missing required key '{key}'. "
                    f"Expected: {{\"tenor_years\": float, \"par_rate\": float}}. "
                    f"Got: {s}"
                )
        require_tenor(s["tenor_years"], f"swap_rates[{i}].tenor_years")
        require_rate(s["par_rate"],     f"swap_rates[{i}].par_rate")
        if s.get("frequency") is not None:
            require_frequency(s["frequency"], f"swap_rates[{i}].frequency")
        if deposit_max_tenor and s["tenor_years"] <= deposit_max_tenor:
            raise FinancialInputError(
                f"swap_rates[{i}].tenor_years = {s['tenor_years']} overlaps with "
                f"deposit tenors (max deposit tenor = {deposit_max_tenor}). "
                "Swap tenors must exceed the longest deposit tenor."
            )
        tenors_seen.append(s["tenor_years"])

    if tenors_seen != sorted(tenors_seen):
        raise FinancialInputError(
            f"Swap tenors must be ascending. Got: {tenors_seen}"
        )


def require_curve_dict(curve: dict) -> None:
    """Validate a curve dict as returned by bootstrap_curve."""
    if "pillars" not in curve:
        raise FinancialInputError(
            "curve must be the dict returned by bootstrap_curve "
            "(expected a 'pillars' key). "
            "Call bootstrap_curve first, then pass its output here."
        )
    if not curve["pillars"]:
        raise FinancialInputError("curve.pillars is empty — cannot price a swap.")
    for i, p in enumerate(curve["pillars"]):
        for key in ("tenor_years", "discount_factor"):
            if key not in p:
                raise FinancialInputError(
                    f"curve.pillars[{i}] is missing '{key}'. "
                    "The curve dict must come directly from bootstrap_curve."
                )
        df = p["discount_factor"]
        if not (0.0 < df <= 1.0):
            raise FinancialInputError(
                f"curve.pillars[{i}].discount_factor = {df} is invalid "
                "(must be in (0, 1])."
            )
