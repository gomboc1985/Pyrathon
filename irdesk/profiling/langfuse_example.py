"""
Level 3 — Production observability with Langfuse
==================================================
Langfuse is an open-source LLM observability platform.
It traces every tool call, tracks costs, and lets you replay sessions.

Install:
    pip install langfuse

Self-host (Docker):
    docker run -p 3000:3000 langfuse/langfuse

Cloud:
    https://cloud.langfuse.com  (free tier available)

Environment variables:
    LANGFUSE_PUBLIC_KEY=pk-...
    LANGFUSE_SECRET_KEY=sk-...
    LANGFUSE_HOST=http://localhost:3000   # or cloud URL

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
WHAT LANGFUSE ADDS OVER LEVEL 1/2
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  ✓ Nested traces: see the full call tree (session → turn → tool)
  ✓ Token attribution per tool, not just per API call
  ✓ Cost calculation in USD (model pricing built in)
  ✓ Session replay: see exactly what Claude was sent and received
  ✓ Dashboards: p50/p99 latency, tokens/day, cost/user
  ✓ Evaluation: score outputs, flag regressions
  ✓ Sampling: log 10% of traffic in production without overhead

PATTERN 1: @observe() decorator (zero-boilerplate)
─────────────────────────────────────────────────────
The @observe() decorator from langfuse.decorators wraps any function
and automatically creates a span in the current trace.
"""

try:
    from langfuse.decorators import observe, langfuse_context
    from langfuse import Langfuse
    HAS_LANGFUSE = True
except ImportError:
    HAS_LANGFUSE = False
    print("langfuse not installed.  Run: pip install langfuse")

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from finance.curve import bootstrap_curve as _bootstrap_curve
from finance.swap  import price_irs as _price_irs

# ── Pattern 1: @observe() on the finance functions directly ──────────────────
# Every call to these functions is automatically traced to Langfuse.
# Works whether called from an MCP server, REST handler, or directly.

if HAS_LANGFUSE:
    @observe(name="bootstrap_curve")
    def bootstrap_curve(deposits, swap_rates):
        # Attach metadata visible in the Langfuse UI
        langfuse_context.update_current_observation(
            input ={"deposits": deposits, "swap_rates": swap_rates},
            metadata={"num_deposits": len(deposits), "num_swaps": len(swap_rates)},
        )
        curve = _bootstrap_curve(deposits, swap_rates)
        langfuse_context.update_current_observation(
            output={"num_pillars": len(curve.to_dict()["pillars"])},
        )
        return curve

    @observe(name="price_irs")
    def price_irs(curve, notional, fixed_rate, tenor_years, **kwargs):
        result = _price_irs(curve, notional, fixed_rate, tenor_years, **kwargs)
        langfuse_context.update_current_observation(
            output=result,
            metadata={"notional": notional, "fixed_rate": fixed_rate},
        )
        return result

else:
    # Fallback: no-op when Langfuse is not installed
    bootstrap_curve = _bootstrap_curve
    price_irs       = _price_irs


# ── Pattern 2: manual trace for an MCP session ───────────────────────────────
# Use this when you want to group all tool calls in one MCP session
# into a single trace with cost attribution.

def run_priced_session_with_trace(user_id: str = "demo"):
    """Run a bootstrap + price workflow wrapped in a Langfuse trace."""
    if not HAS_LANGFUSE:
        print("Skipping Langfuse example — package not installed.")
        return

    langfuse = Langfuse()

    # A trace = one logical session (e.g. one Claude conversation)
    trace = langfuse.trace(
        name    = "ir-desk-mcp-session",
        user_id = user_id,
        tags    = ["mcp", "step5"],
    )

    # A span = one unit of work within the trace
    with trace.span(name="bootstrap_curve") as span:
        deposits   = [{"tenor_years": 0.25, "rate": 0.052},
                      {"tenor_years": 0.50, "rate": 0.054},
                      {"tenor_years": 1.00, "rate": 0.055}]
        swap_rates = [{"tenor_years": 2, "par_rate": 0.056},
                      {"tenor_years": 5, "par_rate": 0.058}]
        span.update(input={"deposits": deposits, "swap_rates": swap_rates})

        curve = _bootstrap_curve(deposits, swap_rates)
        span.update(output=curve.to_dict())

    with trace.span(name="price_irs") as span:
        from finance.curve import YieldCurve
        span.update(input={"fixed_rate": 0.057, "tenor_years": 5})
        result = _price_irs(curve, 1_000_000, 0.057, 5)
        span.update(output=result)

    # Attach the LLM generation cost (if you called the Anthropic API)
    # trace.generation(
    #     name           = "claude-response",
    #     model          = "claude-opus-4-8",
    #     usage          = {"input": 1250, "output": 180},
    #     input          = messages,
    #     output         = response.content,
    # )

    langfuse.flush()
    print(f"Trace sent to Langfuse.  View at: {os.environ.get('LANGFUSE_HOST','https://cloud.langfuse.com')}")
    return result


# ── Pattern 3: OpenTelemetry (enterprise standard) ───────────────────────────
# If your firm already runs OTel (Datadog, Grafana, Jaeger, etc.) use
# opentelemetry-instrumentation-anthropic to auto-instrument the SDK.
#
#   pip install opentelemetry-instrumentation-anthropic opentelemetry-sdk
#
#   from opentelemetry.instrumentation.anthropic import AnthropicInstrumentor
#   AnthropicInstrumentor().instrument()
#
# Every client.messages.create() call now emits an OTel span with:
#   gen_ai.usage.input_tokens
#   gen_ai.usage.output_tokens
#   gen_ai.system = "anthropic"
#   gen_ai.request.model
#
# These map to the OpenTelemetry Semantic Conventions for Gen AI (v1.27+).

if __name__ == "__main__":
    run_priced_session_with_trace()
