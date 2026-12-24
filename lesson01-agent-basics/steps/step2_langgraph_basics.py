"""第 2 步：LangGraph 基础——把第 1 步的循环画成一张图（约 10 分钟）

同一个 agent、同一套工具，换成 LangGraph 写。对照第 1 步：

    第 1 步（手写）                     第 2 步（LangGraph）
    messages 列表                  →   State（messages 字段 + add_messages 合并规则）
    model.invoke(messages)         →   "agent" 节点
    for call in ai.tool_calls ...  →   "tools" 节点（ToolNode）
    if not ai.tool_calls: return   →   条件边 route()
    for step in range(max_steps)   →   tools → agent 的回边 + recursion_limit
    （没有）                        →   checkpointer：图每走一步自动存档，按 thread_id 续上对话

只多了一样东西：checkpointer。下面演示同一个 thread 的第二轮对话能记住第一轮。

运行：
    python steps/step2_langgraph_basics.py            # 两轮对话演示
    python steps/step2_langgraph_basics.py --mermaid  # 打印图结构（可贴到 mermaid.live 看）
    python steps/step2_langgraph_basics.py --offline  # 不需要 API Key（回答是预设的）
"""

from __future__ import annotations

import sys
from datetime import date
from typing import Annotated, TypedDict

from langchain_core.messages import AnyMessage, HumanMessage, SystemMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode

from demo import demo_date, pick_model
from llm_provider import content_text
from trip_planner.tools import TOOLS

SYSTEM_PROMPT = f"""你是旅行助手，可以查航班、查酒店、查攻略，也能下单。
今天是 {date.today().isoformat()}。
需要数据时就调工具，不要编造航班号、酒店或价格。
用户没明确说"订"之前，只查询和推荐，不要调用 book_ 开头的工具。
最后用中文给出简洁的建议。"""


# ---- 1. State：图里流动的数据。Annotated[..., add_messages] 表示节点返回的消息是"追加"而不是"覆盖" ----
class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]


def build_agent(llm, checkpointer=None):
    model = llm.bind_tools(TOOLS)

    # ---- 2. 节点：普通函数，输入 State，返回要更新的字段 ----
    def agent(state: AgentState) -> dict:
        ai = model.invoke([SystemMessage(SYSTEM_PROMPT), *state["messages"]])
        return {"messages": [ai]}

    # ---- 3. 条件边：和第 1 步的 `if not ai.tool_calls` 是同一个判断 ----
    def route(state: AgentState) -> str:
        last = state["messages"][-1]
        return "tools" if last.tool_calls else END

    graph = StateGraph(AgentState)
    graph.add_node("agent", agent)
    # ToolNode 按 tool_calls 执行工具、生成 ToolMessage。
    # handle_tool_errors=True 要自己写：默认只处理"参数不对"，工具内部抛异常会让整张图崩掉
    graph.add_node("tools", ToolNode(TOOLS, handle_tool_errors=True))
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", route, ["tools", END])
    graph.add_edge("tools", "agent")  # 工具跑完回到模型，这条回边就是"循环"

    # ---- 4. 编译。传了 checkpointer，收到输入时、以及每走一步，都会存一份 State 快照 ----
    return graph.compile(checkpointer=checkpointer)


def print_update(update: dict) -> None:
    """打印 stream 吐出来的一次更新：{节点名: 这个节点的输出}"""
    for node, output in update.items():
        if node == "__interrupt__":  # 第 2.5 步才会遇到：图停下来等人
            continue
        for msg in (output or {}).get("messages", []):
            if getattr(msg, "tool_calls", None):
                calls = ", ".join(f"{c['name']}({c['args']})" for c in msg.tool_calls)
                print(f"  [{node}] 要调用：{calls}")
            elif msg.type == "tool":
                print(f"  [{node}] {msg.name} 返回：{msg.content[:80]}{'…' if len(msg.content) > 80 else ''}")


def chat(app, thread_id: str, text: str) -> None:
    config = {
        "configurable": {"thread_id": thread_id},  # 同一个 thread_id = 同一段对话
        "recursion_limit": 20,                     # 收敛保护：最多走 20 步（对应第 1 步的 max_steps）
    }
    print(f"\n用户：{text}")
    # stream_mode="updates"：每个节点跑完吐一次它的输出，方便看执行过程
    for update in app.stream({"messages": [HumanMessage(text)]}, config, stream_mode="updates"):
        print_update(update)
    final = app.get_state(config).values["messages"][-1]
    print(f"\n助手：{content_text(final)}")


if __name__ == "__main__":
    if "--mermaid" in sys.argv:
        # 画图不需要调模型，随便给个占位对象就行
        class _NoLLM:
            def bind_tools(self, tools):
                return self

        print(build_agent(llm=_NoLLM()).get_graph().draw_mermaid())
        sys.exit()

    app = build_agent(pick_model("--offline" in sys.argv), checkpointer=InMemorySaver())
    thread = "demo-thread"
    chat(app, thread, f"我 {demo_date()} 从上海去东京玩 3 天，帮我看看航班和四星以上的酒店。")
    # 第二轮没重复城市和日期——能答对，靠的是 checkpointer 按 thread_id 存下的历史
    chat(app, thread, "酒店换成五星的看看？")

    history = list(app.get_state_history({"configurable": {"thread_id": thread}}))
    print(f"\n这个 thread 一共存了 {len(history)} 个 checkpoint（收到输入时存一个，之后每走一步存一个）：")
    for s in reversed(history):  # 存的时候最新的在前，倒过来按时间看
        print(f"  {s.metadata['source']:<5}  消息 {len(s.values.get('messages', [])):>2} 条  下一步 {', '.join(s.next) or '结束'}")
