"""
Rate conversion between compounding conventions.

All conversions go through continuously-compounded rate as the pivot:

  Simple (S):       FV(T) = 1 + r_s * T
  Continuous (C):   FV(T) = e^(r_c * T)
  Compound-m (M):   FV(T) = (1 + r_m/m)^(m*T)

Key formulae
------------
  S → C:  r_c = ln(1 + r_s * T) / T          [T-dependent!]
  M → C:  r_c = m * ln(1 + r_m / m)           [T-independent]
  C → S:  r_s = (e^(r_c * T) - 1) / T
  C → M:  r_m = m * (e^(r_c / m) - 1)

The `tenor` argument is only needed when the simple convention is involved.
"""
import math

_COMPOUND_FREQ = {
    "compound_annual":      1,
    "compound_semiannual":  2,
    "compound_quarterly":   4,
    "compound_monthly":    12,
}

CONVENTIONS = ("simple", "continuous") + tuple(_COMPOUND_FREQ)


def _to_continuous(rate: float, convention: str, tenor: float) -> float:
    if convention == "continuous":
        return rate
    if convention == "simple":
        if tenor <= 0:
            raise ValueError("tenor must be positive for the simple convention")
        return math.log(1.0 + rate * tenor) / tenor
    m = _COMPOUND_FREQ.get(convention)
    if m is None:
        raise ValueError(f"Unknown convention '{convention}'. Valid: {CONVENTIONS}")
    return m * math.log(1.0 + rate / m)


def _from_continuous(r_c: float, convention: str, tenor: float) -> float:
    if convention == "continuous":
        return r_c
    if convention == "simple":
        if tenor <= 0:
            raise ValueError("tenor must be positive for the simple convention")
        return (math.exp(r_c * tenor) - 1.0) / tenor
    m = _COMPOUND_FREQ.get(convention)
    if m is None:
        raise ValueError(f"Unknown convention '{convention}'. Valid: {CONVENTIONS}")
    return m * (math.exp(r_c / m) - 1.0)


def convert_rate(
    rate: float,
    from_convention: str,
    to_convention: str,
    tenor: float = 1.0,
) -> float:
    """
    Convert `rate` from `from_convention` to `to_convention`.

    Parameters
    ----------
    rate            : the rate to convert (e.g. 0.05 for 5%)
    from_convention : source convention (see CONVENTIONS)
    to_convention   : target convention
    tenor           : years — required when either convention is "simple"

    Returns
    -------
    Converted rate as a float.
    """
    r_c = _to_continuous(rate, from_convention, tenor)
    return _from_continuous(r_c, to_convention, tenor)
