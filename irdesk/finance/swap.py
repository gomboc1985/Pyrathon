"""
Interest rate swap (IRS) pricing.

Vanilla fixed-for-floating swap:
  - Fixed leg  : pays notional * fixed_rate * Δ on each coupon date
  - Floating leg: receives a rate that resets to prevailing market; its PV
                  equals notional * (1 − P(0,T)) under no-arbitrage
                  (the classic replication argument: invest notional at t=0,
                   roll at floating rate, get back notional at T).

NPV conventions
---------------
  pay_fixed = True  → you pay fixed, receive floating (payer swap)
    NPV = floating_leg_pv − fixed_leg_pv

  pay_fixed = False → you receive fixed, pay floating (receiver swap)
    NPV = fixed_leg_pv − floating_leg_pv

Par rate
--------
  S* = (1 − P(0,T)) / A    where A = Σ Δ·P(0,t_i)  (the annuity factor)

DV01
----
  Dollar value of a 1 bp (0.01%) parallel upward shift in all zero rates.
  Computed by finite difference: reprice after bumping the full curve.
"""
from typing import Union
from .curve import YieldCurve


def price_irs(
    curve: Union[YieldCurve, dict],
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
    curve       : YieldCurve (or its to_dict() output — accepted for MCP callers)
    notional    : notional principal (e.g. 1_000_000)
    fixed_rate  : annual fixed coupon rate (e.g. 0.055 for 5.5%)
    tenor_years : swap maturity in years
    pay_fixed   : True = payer swap (pay fixed, receive floating)
    frequency   : coupon payments per year (2 = semi-annual)

    Returns
    -------
    dict with keys: npv, fixed_leg_pv, floating_leg_pv, par_rate, dv01
    """
    if isinstance(curve, dict):
        curve = YieldCurve.from_dict(curve)

    dt   = 1.0 / frequency
    n    = round(tenor_years * frequency)
    dates = [i * dt for i in range(1, n + 1)]

    annuity       = sum(dt * curve.discount_factor(t) for t in dates)
    fixed_leg_pv  = notional * fixed_rate * annuity
    floating_leg_pv = notional * (1.0 - curve.discount_factor(tenor_years))

    npv = (floating_leg_pv - fixed_leg_pv) if pay_fixed else (fixed_leg_pv - floating_leg_pv)

    par_rate = (1.0 - curve.discount_factor(tenor_years)) / annuity

    # DV01: reprice after a 1bp upward parallel shift
    bumped        = curve.bump_zero_rates(0.0001)
    ann_b         = sum(dt * bumped.discount_factor(t) for t in dates)
    fixed_b       = notional * fixed_rate * ann_b
    floating_b    = notional * (1.0 - bumped.discount_factor(tenor_years))
    npv_b         = (floating_b - fixed_b) if pay_fixed else (fixed_b - floating_b)
    dv01          = npv_b - npv

    return {
        "npv":             round(npv, 4),
        "fixed_leg_pv":    round(fixed_leg_pv, 4),
        "floating_leg_pv": round(floating_leg_pv, 4),
        "par_rate":        round(par_rate, 8),
        "dv01":            round(dv01, 4),
    }
