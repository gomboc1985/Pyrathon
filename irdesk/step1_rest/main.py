"""
Step 1 — REST API
=================
Standard HTTP server built with FastAPI.

Run:
    pip install -e ".[rest]"
    uvicorn step1_rest.main:app --reload

Then explore the auto-generated docs at http://localhost:8000/docs

The three endpoints below are thin wrappers around the finance/ library.
Notice the boilerplate this layer requires:
  - A separate schemas.py file with Pydantic request/response models
  - Explicit HTTP verbs (POST) and URL paths
  - HTTPException for error propagation
  - uvicorn for the transport
An LLM wanting to call this API must know the URLs, verbs, and JSON shape.
"""
import uvicorn
from fastapi import FastAPI, HTTPException

from finance.rates import convert_rate
from finance.curve import bootstrap_curve
from finance.swap import price_irs

from .schemas import (
    RateConvertRequest, RateConvertResponse,
    BootstrapRequest, BootstrapResponse, CurvePillar,
    SwapPriceRequest, SwapPriceResponse,
)

app = FastAPI(
    title="IR Desk – REST API",
    description=(
        "Mathematical finance endpoints.\n\n"
        "**Step 1** of the MCP learning exercise — compare with step2_mcp/main.py "
        "to see how the same logic is exposed over the MCP protocol."
    ),
    version="1.0.0",
)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/rates/convert", response_model=RateConvertResponse)
def rates_convert(req: RateConvertRequest):
    """Convert an interest rate between compounding conventions."""
    try:
        result = convert_rate(req.rate, req.from_convention, req.to_convention, req.tenor)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return RateConvertResponse(
        input_rate=req.rate,
        from_convention=req.from_convention,
        to_convention=req.to_convention,
        tenor=req.tenor,
        output_rate=result,
    )


@app.post("/curve/bootstrap", response_model=BootstrapResponse)
def curve_bootstrap(req: BootstrapRequest):
    """Bootstrap a zero-coupon yield curve from deposit and swap par rates."""
    try:
        deposits   = [d.model_dump() for d in req.deposits]
        swap_rates = [s.model_dump() for s in req.swap_rates]
        curve = bootstrap_curve(deposits, swap_rates)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    pillars = [CurvePillar(**p) for p in curve.to_dict()["pillars"]]
    return BootstrapResponse(pillars=pillars)


@app.post("/swap/price", response_model=SwapPriceResponse)
def swap_price(req: SwapPriceRequest):
    """Price a fixed-for-floating IRS. Bootstraps the curve from market quotes inline."""
    try:
        deposits   = [d.model_dump() for d in req.deposits]
        swap_rates = [s.model_dump() for s in req.swap_rates]
        curve  = bootstrap_curve(deposits, swap_rates)
        result = price_irs(
            curve=curve,
            notional=req.notional,
            fixed_rate=req.fixed_rate,
            tenor_years=req.tenor_years,
            pay_fixed=req.pay_fixed,
            frequency=req.frequency,
        )
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return SwapPriceResponse(**result)


if __name__ == "__main__":
    uvicorn.run("step1_rest.main:app", host="0.0.0.0", port=8000, reload=True)
