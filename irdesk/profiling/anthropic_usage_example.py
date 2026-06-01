"""
Level 2 — Exact token counts via the Anthropic SDK
====================================================
When you drive Claude programmatically (via the Python SDK), every
response object carries precise token counts in its `.usage` field.
This is the ground truth — it matches what Anthropic bills you for.

Unlike Level 1 (payload estimation), this covers the FULL context:
  ✓ tool definitions sent at the start of the conversation
  ✓ system prompt
  ✓ all conversation turns (user + assistant)
  ✓ all tool call arguments + results
  ✓ Claude's own reasoning (in extended-thinking mode)

Run:
    pip install anthropic
    ANTHROPIC_API_KEY=sk-... python -m profiling.anthropic_usage_example
"""

import os
import json
import anthropic

# ── Tool definitions (mirror of step2_mcp tools) ─────────────────────────────
# In a real setup these come from the MCP server via the client SDK.
# Here we define them inline to keep the example self-contained.

TOOLS = [
    {
        "name": "bootstrap_curve",
        "description": (
            "Bootstrap a zero-coupon yield curve from deposit and swap par rates. "
            "deposits: list of {tenor_years, rate}.  "
            "swap_rates: list of {tenor_years, par_rate, frequency}. "
            "Returns a curve dict; pass directly to price_irs."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "deposits":   {"type": "array", "items": {"type": "object"}},
                "swap_rates": {"type": "array", "items": {"type": "object"}},
            },
            "required": ["deposits"],
        },
    },
    {
        "name": "price_irs",
        "description": (
            "Price a fixed-for-floating IRS.  "
            "curve: output of bootstrap_curve.  "
            "notional, fixed_rate, tenor_years, pay_fixed, frequency."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "curve":       {"type": "object"},
                "notional":    {"type": "number"},
                "fixed_rate":  {"type": "number"},
                "tenor_years": {"type": "number"},
                "pay_fixed":   {"type": "boolean"},
                "frequency":   {"type": "integer"},
            },
            "required": ["curve", "notional", "fixed_rate", "tenor_years"],
        },
    },
]

# ── Simulated tool execution (normally done by the MCP server) ────────────────

def execute_tool(name: str, inputs: dict) -> dict:
    """Simulate tool execution — in production this is an MCP call."""
    import sys, os
    sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
    from finance.curve import bootstrap_curve
    from finance.swap  import price_irs

    if name == "bootstrap_curve":
        curve = bootstrap_curve(
            inputs.get("deposits", []),
            inputs.get("swap_rates", []),
        )
        return curve.to_dict()

    if name == "price_irs":
        from finance.curve import YieldCurve
        curve = YieldCurve.from_dict(inputs["curve"])
        return price_irs(
            curve       = curve,
            notional    = inputs["notional"],
            fixed_rate  = inputs["fixed_rate"],
            tenor_years = inputs["tenor_years"],
            pay_fixed   = inputs.get("pay_fixed", True),
            frequency   = inputs.get("frequency", 2),
        )

    raise ValueError(f"Unknown tool: {name}")


# ── Agentic loop with token tracking ─────────────────────────────────────────

def run_with_usage_tracking(user_prompt: str):
    """
    Drive Claude through a tool-use conversation and print exact token counts
    at each step.  Accumulates a running total across all API calls in the session.
    """
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        print("Set ANTHROPIC_API_KEY to run this example.")
        return

    client   = anthropic.Anthropic(api_key=api_key)
    messages = [{"role": "user", "content": user_prompt}]

    cumulative_input  = 0
    cumulative_output = 0
    turn              = 0

    print(f"\nPrompt: {user_prompt}\n{'─'*60}")

    while True:
        turn += 1
        response = client.messages.create(
            model      = "claude-opus-4-8",
            max_tokens = 1024,
            tools      = TOOLS,
            messages   = messages,
        )

        # ── Exact token counts from the SDK ───────────────────────────────────
        u = response.usage
        cumulative_input  += u.input_tokens
        cumulative_output += u.output_tokens
        cache_hit   = getattr(u, "cache_read_input_tokens",  0)
        cache_write = getattr(u, "cache_creation_input_tokens", 0)

        print(f"\nTurn {turn} [{response.stop_reason}]")
        print(f"  input_tokens          : {u.input_tokens:6d}   (cumulative: {cumulative_input})")
        print(f"  output_tokens         : {u.output_tokens:6d}   (cumulative: {cumulative_output})")
        if cache_hit:
            print(f"  cache_read_tokens     : {cache_hit:6d}   ← tokens served from cache (not re-billed)")
        if cache_write:
            print(f"  cache_creation_tokens : {cache_write:6d}   ← tokens written to cache this turn")

        if response.stop_reason == "end_turn":
            # Claude is done; print final answer
            for block in response.content:
                if hasattr(block, "text"):
                    print(f"\nFinal answer:\n{block.text}")
            break

        if response.stop_reason == "tool_use":
            # Execute each tool and feed results back
            messages.append({"role": "assistant", "content": response.content})
            tool_results = []
            for block in response.content:
                if block.type == "tool_use":
                    print(f"  → tool call: {block.name}({list(block.input.keys())})")
                    result = execute_tool(block.name, block.input)
                    result_json = json.dumps(result)
                    print(f"    result: {len(result_json)} chars  ≈ {len(result_json)//4} tokens")
                    tool_results.append({
                        "type":        "tool_result",
                        "tool_use_id": block.id,
                        "content":     result_json,
                    })
            messages.append({"role": "user", "content": tool_results})

    print(f"\n{'─'*60}")
    print(f"SESSION TOTAL  input={cumulative_input}  output={cumulative_output}  "
          f"sum={cumulative_input + cumulative_output}")


if __name__ == "__main__":
    run_with_usage_tracking(
        "Bootstrap a yield curve from these deposits: "
        "3M at 5.2%, 6M at 5.4%, 1Y at 5.5%; "
        "and swaps: 2Y at 5.6%, 5Y at 5.8%. "
        "Then price a 5-year payer IRS with fixed rate 5.7% on 1M notional. "
        "Report the NPV and DV01."
    )
