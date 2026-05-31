"""
Yield curve bootstrapping.

Given market quotes for:
  - Cash deposits   (short end, simple rate)
  - Par swap rates  (long end, semi-annual or other frequency)

Produces a zero-coupon yield curve (continuously compounded).

Bootstrap algorithm
-------------------
1. Deposits → direct discount factors:
       P(0,T) = 1 / (1 + r_simple * T)

2. Swaps → iterative bootstrap.
   A par swap with rate S, payment dates t_1,...,t_n, period Δ satisfies:
       S·Δ·Σ P(0,t_i) + P(0,t_n) = 1
   Rearranging for the unknown last discount factor:
       P(0,t_n) = (1 − S·Δ · Σ_{i<n} P(0,t_i)) / (1 + S·Δ)
   Intermediate dates before t_n use piecewise-constant-forward interpolation.

Interpolation
-------------
Linear on log(P), i.e. piecewise-constant instantaneous forward rates.
This is the standard market interpolation that avoids arbitrage across pillars.
"""
import math
from dataclasses import dataclass, field
from typing import List, Tuple


@dataclass
class YieldCurve:
    """Zero-coupon yield curve with piecewise-constant forward rates."""

    _pillars: List[Tuple[float, float]] = field(default_factory=list)

    # ── construction ──────────────────────────────────────────────────────────

    def add_pillar(self, tenor: float, df: float) -> None:
        """Append a (tenor, discount-factor) pillar; keeps list sorted by tenor."""
        if df <= 0.0:
            raise ValueError(f"Discount factor must be positive (got {df} at T={tenor})")
        log_df = math.log(df)
        self._pillars.append((tenor, log_df))
        self._pillars.sort(key=lambda x: x[0])

    @classmethod
    def from_dict(cls, d: dict) -> "YieldCurve":
        """Reconstruct a YieldCurve from the serialised dict returned by to_dict()."""
        curve = cls()
        for p in d.get("pillars", []):
            curve.add_pillar(p["tenor_years"], p["discount_factor"])
        return curve

    # ── queries ───────────────────────────────────────────────────────────────

    def discount_factor(self, t: float) -> float:
        """Interpolated/extrapolated discount factor at tenor t (years)."""
        if not self._pillars:
            raise ValueError("Curve is empty")
        tenors  = [p[0] for p in self._pillars]
        log_dfs = [p[1] for p in self._pillars]

        if t <= tenors[0]:
            # Flat forward from the first pillar
            zero = -log_dfs[0] / tenors[0]
            return math.exp(-zero * t)
        if t >= tenors[-1]:
            # Flat forward from the last pillar
            zero = -log_dfs[-1] / tenors[-1]
            return math.exp(-zero * t)

        # Linear interpolation on log(df) = piecewise-constant forwards
        for i in range(len(tenors) - 1):
            if tenors[i] <= t <= tenors[i + 1]:
                alpha = (t - tenors[i]) / (tenors[i + 1] - tenors[i])
                log_df = log_dfs[i] + alpha * (log_dfs[i + 1] - log_dfs[i])
                return math.exp(log_df)

        raise AssertionError(f"Interpolation unreachable for t={t}")

    def zero_rate(self, t: float) -> float:
        """Continuously-compounded zero rate at tenor t."""
        return -math.log(self.discount_factor(t)) / t

    def bump_zero_rates(self, shift: float) -> "YieldCurve":
        """Return a new curve with all zero rates parallel-shifted by `shift`."""
        bumped = YieldCurve()
        for t, log_df in self._pillars:
            z = -log_df / t
            bumped.add_pillar(t, math.exp(-(z + shift) * t))
        return bumped

    # ── serialisation ─────────────────────────────────────────────────────────

    def to_dict(self) -> dict:
        """Serialise to a plain dict safe for JSON / MCP tool returns."""
        return {
            "pillars": [
                {
                    "tenor_years":      round(t, 6),
                    "zero_rate":        round(self.zero_rate(t), 8),
                    "discount_factor":  round(math.exp(log_df), 8),
                }
                for t, log_df in self._pillars
            ]
        }


# ── public entry point ────────────────────────────────────────────────────────

def bootstrap_curve(
    deposits: List[dict],
    swap_rates: List[dict],
) -> YieldCurve:
    """
    Bootstrap a zero-coupon yield curve from market instruments.

    Parameters
    ----------
    deposits   : list of {"tenor_years": float, "rate": float}
                 Cash-deposit quotes; rate is in simple convention.
    swap_rates : list of {"tenor_years": float, "par_rate": float,
                          "frequency": int}   (frequency defaults to 2)
                 Par (mid-market) swap rates.

    Returns
    -------
    YieldCurve with one pillar per instrument.
    """
    curve = YieldCurve()

    # ── Step 1: cash deposits ─────────────────────────────────────────────────
    for dep in sorted(deposits, key=lambda x: x["tenor_years"]):
        t, r = dep["tenor_years"], dep["rate"]
        curve.add_pillar(t, 1.0 / (1.0 + r * t))

    # ── Step 2: swap par rates ────────────────────────────────────────────────
    for swap in sorted(swap_rates, key=lambda x: x["tenor_years"]):
        T   = swap["tenor_years"]
        S   = swap["par_rate"]
        m   = swap.get("frequency", 2)
        dt  = 1.0 / m

        coupon_dates = [i * dt for i in range(1, round(T * m) + 1)]

        # Self-consistent bootstrap: find df_T such that, with df_T already
        # in the curve (enabling interpolation for intermediate dates between
        # the last known pillar and T), the par swap condition holds exactly:
        #   S · Σ Δ · P(0,tᵢ) + P(0,T) = 1
        df_T = _solve_df_bisection(curve, coupon_dates, T, S, dt)
        curve.add_pillar(T, df_T)

    return curve


# ── Private helpers ───────────────────────────────────────────────────────────

def _solve_df_bisection(
    curve: YieldCurve,
    coupon_dates: list,
    T: float,
    S: float,
    dt: float,
    tol: float = 1e-12,
) -> float:
    """
    Find P(0,T) so that the par swap condition holds self-consistently.

    Why bisection and not the closed-form formula?
    -----------------------------------------------
    The naive formula  P(0,T) = (1 − S·Σ_partial) / (1 + S·Δ)  computes the
    partial annuity *before* P(0,T) is known, using extrapolation for dates
    after the last existing pillar.  Once P(0,T) is added, those same dates are
    *interpolated* between the previous pillar and T, yielding different discount
    factors and a small calibration error in the par rate.

    Here we temporarily add a trial P(0,T) to the curve, compute the full annuity
    (now using self-consistent interpolation), and iterate until the par condition
    S·A + P = 1 is satisfied.  60 bisection steps give ~1e-18 accuracy.
    """
    def residual(df_T: float) -> float:
        tmp = YieldCurve()
        tmp._pillars = list(curve._pillars)
        tmp.add_pillar(T, df_T)
        annuity = sum(dt * tmp.discount_factor(t) for t in coupon_dates)
        return S * annuity + df_T - 1.0

    # g is monotone increasing in df_T (larger df → larger annuity → larger g)
    lo, hi = 1e-6, 1.0 - 1e-6
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if residual(mid) > 0.0:
            hi = mid
        else:
            lo = mid
        if hi - lo < tol:
            break

    return 0.5 * (lo + hi)
