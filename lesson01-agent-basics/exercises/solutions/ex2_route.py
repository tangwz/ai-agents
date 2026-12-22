"""练习 2 参考答案（和 steps/step2_5_confirm_booking.py 里的 route 一样）"""

from __future__ import annotations

from langgraph.graph import END

from trip_planner.tools import SIDE_EFFECT_TOOLS


def route(state: dict) -> str:
    calls = state["messages"][-1].tool_calls
    if not calls:
        return END
    return "confirm" if any(c["name"] in SIDE_EFFECT_TOOLS for c in calls) else "tools"
