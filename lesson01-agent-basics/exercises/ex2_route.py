"""练习 2（配第 2 步）：改条件边，让下单先去人工确认

目标：体会"控制流 = 条件边返回哪个节点名"。这就是第 2.5 步的第一半，先自己写，再看答案。
要求：
  - 没有工具调用                       → END
  - 工具调用里有任何一个会下单（SIDE_EFFECT_TOOLS）→ "confirm"
  - 其它                               → "tools"
验收：python exercises/ex2_route.py
"""

from __future__ import annotations

from langgraph.graph import END

from trip_planner.tools import SIDE_EFFECT_TOOLS


def route(state: dict) -> str:
    calls = state["messages"][-1].tool_calls
    raise NotImplementedError  # TODO：用上 calls、SIDE_EFFECT_TOOLS、END


if __name__ == "__main__":
    import checks

    checks.run(checks.check_route, route)
