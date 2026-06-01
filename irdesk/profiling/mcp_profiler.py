"""
MCP Token Profiler
==================
Decorator-based profiling for FastMCP tool functions.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
THREE LEVELS OF TOKEN OBSERVABILITY
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Level 1 – Payload estimation  (THIS MODULE, server-side)
  What it measures : chars in/out of each tool call → ~tokens
  Accuracy         : approximate  (≈ chars / 4)
  Blind spots      : tool definitions, system prompt,
                     conversation history, Claude's own reasoning
  No extra deps    : pure stdlib

Level 2 – Anthropic SDK usage metadata  (client-side, exact)
  What it measures : input_tokens / output_tokens per API call
  Accuracy         : exact  (straight from the billing counter)
  How to access    : response.usage on every client.messages.create()
  Covers           : the FULL context window, not just tool payloads
  See              : profiling/anthropic_usage_example.py

Level 3 – Observability platforms  (production standard)
  What it adds     : dashboards, cost attribution, trace replay,
                     alerts, sampling, multi-session analytics
  Open-source      : Langfuse  (pip install langfuse)
  Hosted           : LangSmith, Arize Phoenix, Braintrust, Helicone
  Standard         : OpenTelemetry + OpenLLMetry SDK instrumentation
  See              : profiling/langfuse_example.py

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
USAGE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

    from profiling.mcp_profiler import SessionProfiler

    profiler = SessionProfiler()

    @mcp.tool()
    @profiler.track          # ← one decorator, no other changes
    def bootstrap_curve(deposits, swap_rates):
        ...

    # Expose session stats as a tool so Claude can self-report:
    mcp.add_tool(profiler.stats_tool())
"""

import json
import time
import asyncio
import functools
from dataclasses import dataclass, field
from typing import Callable, Any


# ── Data model ────────────────────────────────────────────────────────────────

@dataclass
class ToolCallRecord:
    tool:           str
    input_chars:    int
    output_chars:   int
    input_tokens:   int     # estimated
    output_tokens:  int     # estimated
    duration_ms:    float
    timestamp:      float = field(default_factory=time.time)


# ── Core profiler ─────────────────────────────────────────────────────────────

class SessionProfiler:
    """
    Accumulates per-tool payload statistics for one MCP server session.

    Attach via @profiler.track on each @mcp.tool() function.
    One profiler instance = one server process = one session.
    """

    def __init__(self, chars_per_token: float = 4.0):
        self._chars_per_token = chars_per_token
        self._calls: list[ToolCallRecord] = []

    # ── Decorator ─────────────────────────────────────────────────────────────

    def track(self, fn: Callable) -> Callable:
        """
        Wrap a tool function to measure input/output payload sizes and latency.

        Works with both sync and async functions.  Apply AFTER @mcp.tool():

            @mcp.tool()
            @profiler.track
            async def my_tool(...):
                ...
        """
        @functools.wraps(fn)
        async def async_wrapper(*args, **kwargs):
            return await self._run_async(fn, args, kwargs)

        @functools.wraps(fn)
        def sync_wrapper(*args, **kwargs):
            return self._run_sync(fn, args, kwargs)

        return async_wrapper if asyncio.iscoroutinefunction(fn) else sync_wrapper

    # ── Internal runners ──────────────────────────────────────────────────────

    async def _run_async(self, fn, args, kwargs):
        in_chars = _measure(kwargs)
        t0 = time.perf_counter()
        result = await fn(*args, **kwargs)
        elapsed_ms = (time.perf_counter() - t0) * 1000
        out_chars = _measure(result)
        self._record(fn.__name__, in_chars, out_chars, elapsed_ms)
        return result

    def _run_sync(self, fn, args, kwargs):
        in_chars = _measure(kwargs)
        t0 = time.perf_counter()
        result = fn(*args, **kwargs)
        elapsed_ms = (time.perf_counter() - t0) * 1000
        out_chars = _measure(result)
        self._record(fn.__name__, in_chars, out_chars, elapsed_ms)
        return result

    def _record(self, name, in_chars, out_chars, elapsed_ms):
        cpt = self._chars_per_token
        self._calls.append(ToolCallRecord(
            tool          = name,
            input_chars   = in_chars,
            output_chars  = out_chars,
            input_tokens  = int(in_chars  / cpt),
            output_tokens = int(out_chars / cpt),
            duration_ms   = elapsed_ms,
        ))

    # ── Queries ───────────────────────────────────────────────────────────────

    def summary(self) -> dict:
        """Return a structured summary of all tool calls so far."""
        by_tool: dict[str, dict] = {}
        for c in self._calls:
            s = by_tool.setdefault(c.tool, {
                "calls": 0, "input_chars": 0, "output_chars": 0,
                "input_tokens_est": 0, "output_tokens_est": 0, "duration_ms": 0.0,
            })
            s["calls"]             += 1
            s["input_chars"]       += c.input_chars
            s["output_chars"]      += c.output_chars
            s["input_tokens_est"]  += c.input_tokens
            s["output_tokens_est"] += c.output_tokens
            s["duration_ms"]       += c.duration_ms

        total_in  = sum(c.input_tokens  for c in self._calls)
        total_out = sum(c.output_tokens for c in self._calls)

        return {
            "total_calls":           len(self._calls),
            "total_input_tokens_est":  total_in,
            "total_output_tokens_est": total_out,
            "total_tokens_est":        total_in + total_out,
            "by_tool":                 by_tool,
            "coverage_note": (
                "Estimates cover tool call args + results only.  "
                "NOT included: tool definitions (~1 000 tokens once per session), "
                "system prompt, conversation history, Claude reasoning tokens.  "
                "For the full picture use the Anthropic SDK response.usage field."
            ),
        }

    def call_log(self) -> list[dict]:
        """Return every individual tool call as a list."""
        return [
            {
                "seq":         i + 1,
                "tool":        c.tool,
                "input_tok":   c.input_tokens,
                "output_tok":  c.output_tokens,
                "duration_ms": round(c.duration_ms, 1),
            }
            for i, c in enumerate(self._calls)
        ]

    def reset(self):
        """Clear accumulated stats (useful between test runs)."""
        self._calls.clear()

    # ── MCP tool factory ──────────────────────────────────────────────────────

    def stats_tool(self) -> Callable:
        """
        Return a ready-made @mcp.tool()-compatible function that exposes
        session stats to Claude, so it can self-report token consumption.

        Usage:
            mcp.add_tool(profiler.stats_tool())
        """
        profiler_ref = self

        def get_session_stats(include_call_log: bool = False) -> dict:
            """
            Return token consumption statistics for this MCP session.

            Reports estimated token cost of tool call payloads (args + results).
            Does NOT include tool definitions, system prompt, or conversation
            history — use the Anthropic SDK response.usage for those.

            include_call_log: if True, include per-call breakdown.
            """
            stats = profiler_ref.summary()
            if include_call_log:
                stats["call_log"] = profiler_ref.call_log()
            return stats

        return get_session_stats


# ── Helpers ───────────────────────────────────────────────────────────────────

def _measure(obj: Any) -> int:
    """Serialise obj to JSON and return char count (proxy for token count)."""
    try:
        return len(json.dumps(obj, default=str))
    except Exception:
        return len(str(obj))
