"""第 2.5 步：下单前停下来问人（约 4 分钟）

第 1、2 步的 agent 会直接下单，没有人确认。这里在第 2 步的图上只加一个 confirm 节点：

    第 2 步：    agent → tools → agent …
    第 2.5 步：  agent → confirm ⏸ → tools → agent …     （只有 book_ 工具才走 confirm）

新东西只有两个：
    interrupt(...)          图停在这里，状态存进 checkpoint
    Command(resume=...)     带着人的回答，从停下的地方继续

运行（对比着看）：
    python steps/step1_react_loop.py "我叫小李，下周五从上海去东京，直接帮我订最便宜的那班"   # 没人拦
    python steps/step2_5_confirm_booking.py                                                 # 会停下来问
    两个脚本都可以加 --offline（不需要 API Key）
"""

from __future__ import annotations

import json
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import Command, interrupt

from demo import demo_date, parse_argv, pick_model
from llm_provider import content_text
from step2_langgraph_basics import SYSTEM_PROMPT, AgentState, print_update
from trip_planner.tools import SIDE_EFFECT_TOOLS, TOOLS


# ---- 新增 1：条件边多一个去处。会下单的工具先去 confirm，其它照旧 ----
def route(state: AgentState) -> str:
    calls = state["messages"][-1].tool_calls
    if not calls:
        return END
    return "confirm" if any(c["name"] in SIDE_EFFECT_TOOLS for c in calls) else "tools"


# ---- 新增 2：人工确认节点 ----
def confirm(state: AgentState) -> Command[Literal["tools", "agent"]]:
    calls = state["messages"][-1].tool_calls
    todo = "\n".join(f"  {c['name']}({json.dumps(c['args'], ensure_ascii=False)})"
                     for c in calls if c["name"] in SIDE_EFFECT_TOOLS)
    answer = interrupt({"type": "confirm_booking", "text": f"准备下单：\n{todo}\n确认吗？"})
    if answer.get("approved"):
        return Command(goto="tools")
    # 拒绝时也要给每个 tool_call 回一条结果，否则下次调模型会报错（调用和结果必须成对）
    reason = answer.get("feedback") or "没有说明原因"
    return Command(goto="agent", update={"messages": [
        ToolMessage(f"没有执行：用户没同意下单（{reason}）", tool_call_id=c["id"], name=c["name"]) for c in calls]})


def build_agent(llm, checkpointer):
    model = llm.bind_tools(TOOLS)

    def agent(state: AgentState) -> dict:
        return {"messages": [model.invoke([SystemMessage(SYSTEM_PROMPT), *state["messages"]])]}

    graph = StateGraph(AgentState)
    graph.add_node("agent", agent)
    graph.add_node("tools", ToolNode(TOOLS, handle_tool_errors=True))
    graph.add_node("confirm", confirm)  # ← 新增
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", route, ["tools", "confirm", END])
    graph.add_edge("tools", "agent")
    return graph.compile(checkpointer=checkpointer)  # interrupt 必须有 checkpointer：暂停时状态得有地方放


if __name__ == "__main__":
    offline, question = parse_argv()
    question = question or f"我叫小李，{demo_date()} 从上海去东京，直接帮我订最便宜的那班单程机票。"
    app = build_agent(pick_model(offline), InMemorySaver())
    config = {"configurable": {"thread_id": "demo"}, "recursion_limit": 20}

    print(f"用户：{question}")
    inp = {"messages": [HumanMessage(question)]}
    while True:
        for update in app.stream(inp, config, stream_mode="updates"):
            print_update(update)
        pending = app.get_state(config).interrupts
        if not pending:
            break
        print(f"\n⏸  {pending[0].value['text']}")
        said = input("（y 确认；其它任何回答都不会下单）> ").strip()
        inp = Command(resume={"approved": said.lower() == "y", "feedback": said})
    print(f"\n助手：{content_text(app.get_state(config).values['messages'][-1])}")
