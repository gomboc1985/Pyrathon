from typing import List, Optional
from pydantic import BaseModel, Field


# ── Rate conversion ───────────────────────────────────────────────────────────

class RateConvertRequest(BaseModel):
    rate: float = Field(..., description="Rate to convert (e.g. 0.05 for 5%)")
    from_convention: str = Field(
        ...,
        description=(
            "Source convention. One of: simple, continuous, "
            "compound_annual, compound_semiannual, compound_quarterly"
        ),
    )
    to_convention: str = Field(..., description="Target convention (same choices)")
    tenor: float = Field(
        1.0,
        description="Tenor in years. Required when either convention is 'simple'.",
    )


class RateConvertResponse(BaseModel):
    input_rate: float
    from_convention: str
    to_convention: str
    tenor: float
    output_rate: float


# ── Yield curve bootstrapping ─────────────────────────────────────────────────

class DepositQuote(BaseModel):
    tenor_years: float = Field(..., description="Tenor in years (e.g. 0.25 for 3M)")
    rate: float = Field(..., description="Simple deposit rate")


class SwapQuote(BaseModel):
    tenor_years: float = Field(..., description="Swap maturity in years")
    par_rate: float = Field(..., description="Par (mid-market) swap rate")
    frequency: int = Field(2, description="Coupon payments per year")


class CurvePillar(BaseModel):
    tenor_years: float
    zero_rate: float
    discount_factor: float


class BootstrapRequest(BaseModel):
    deposits: List[DepositQuote]
    swap_rates: List[SwapQuote] = Field(default_factory=list)


class BootstrapResponse(BaseModel):
    pillars: List[CurvePillar]


# ── IRS pricing ───────────────────────────────────────────────────────────────

class SwapPriceRequest(BaseModel):
    # Market data used to build the curve on the fly
    deposits: List[DepositQuote]
    swap_rates: List[SwapQuote] = Field(default_factory=list)

    # Swap terms
    notional: float = Field(1_000_000.0, description="Notional principal")
    fixed_rate: float = Field(..., description="Fixed leg coupon rate")
    tenor_years: float = Field(..., description="Swap maturity in years")
    pay_fixed: bool = Field(
        True,
        description="True = payer swap (you pay fixed, receive floating)",
    )
    frequency: int = Field(2, description="Coupon payments per year")


class SwapPriceResponse(BaseModel):
    npv: float
    fixed_leg_pv: float
    floating_leg_pv: float
    par_rate: Optional[float]
    dv01: float
