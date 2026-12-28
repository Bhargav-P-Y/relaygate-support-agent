"""Hard execution-budget guardrails for agent turns, tool calls, and USD spend."""

from __future__ import annotations

import math


class LoopGuard:
    """Stops runaway agent loops deterministically."""

    def __init__(
        self,
        max_turns: int = 8,
        max_tool_calls: int = 12,
        max_cost_usd: float = 0.25,
    ) -> None:
        if (
            max_turns < 1
            or max_tool_calls < 0
            or isinstance(max_cost_usd, bool)
            or not math.isfinite(max_cost_usd)
            or max_cost_usd < 0
        ):
            raise ValueError("Invalid LoopGuard limits.")
        self.max_turns = max_turns
        self.max_tool_calls = max_tool_calls
        self.max_cost_usd = max_cost_usd
        self.turns = 0
        self.tool_calls = 0
        self.total_cost_usd = 0.0

    def record_turn(self, cost_usd: float = 0.0) -> str | None:
        if isinstance(cost_usd, bool) or not math.isfinite(cost_usd) or cost_usd < 0:
            return "INVALID_COST_USD"
        next_turns = self.turns + 1
        next_cost = self.total_cost_usd + cost_usd
        if next_turns > self.max_turns:
            return "MAX_TURNS_EXCEEDED"
        if next_cost > self.max_cost_usd:
            return "MAX_COST_USD_EXCEEDED"
        self.turns = next_turns
        self.total_cost_usd = next_cost
        return None

    def record_tool_call(self) -> str | None:
        if self.tool_calls + 1 > self.max_tool_calls:
            return "MAX_TOOL_CALLS_EXCEEDED"
        self.tool_calls += 1
        return None
