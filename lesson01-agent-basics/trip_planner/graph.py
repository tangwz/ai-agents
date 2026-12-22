"""把节点连成图。

    parse_request
        ├─ research_flights ┐
        ├─ research_hotels  ├─ select_options ─ confirm_booking ⏸ ─ book ─ draft_itinerary ─┐
        └─ research_guide   ┘        ↑               │                                      ↓
                                     └── 换方案 ─────┘            revise_itinerary ⇄ verify_itinerary
                                                                        ↑                 ↓
                                                     interpret_feedback ←─ review ⏸ ─→ finalize
                                                        ↓       ↑
                                                     ask_user ⏸ ┘

    ⏸ = interrupt，图在这里暂停等人；状态由 checkpointer 存着，哪怕进程退出也能接着跑。
"""

from __future__ import annotations

from datetime import date

from langgraph.graph import END, START, StateGraph

from llm_provider import get_chat_model

from .nodes import MAX_AUTO_REPAIRS, TripPlannerNodes
from .state import TripState


def _after_select(state: TripState) -> str:
    return END if state.get("status") == "failed" else "confirm_booking"


def _after_confirm(state: TripState) -> str:
    if state.get("status") == "cancelled":
        return END
    return "select_options" if state.get("selection_feedback") else "book"


def _after_book(state: TripState) -> str:
    return END if state.get("status") == "failed" else "draft_itinerary"


def _after_verify(state: TripState) -> str:
    # 收敛：有问题就自动修，但最多 MAX_AUTO_REPAIRS 次；修不好就带着问题交给人
    if state.get("violations") and state.get("repair_attempts", 0) < MAX_AUTO_REPAIRS:
        return "revise_itinerary"
    return "review"


def _after_review(state: TripState) -> str:
    if state.get("status") == "approved":
        return "finalize"
    return "interpret_feedback" if state.get("feedback") else "review"  # 没说清楚就继续等


def _after_interpret(state: TripState) -> str:
    return {"approve": "finalize", "ask": "ask_user", "replan": "revise_itinerary"}[state["decision"]["action"]]


def build_trip_planner(llm=None, checkpointer=None, today: date | None = None):
    """编译 Trip Planner 图。

    Args:
        llm: 聊天模型；不传就按环境变量创建（见 llm_provider）
        checkpointer: 必须传才能用 interrupt（暂停要有地方存状态）。
            上课演示用 SqliteSaver（进程重启也能续），测试用 InMemorySaver。
        today: 解析"下周五"这类相对日期用，测试时固定住
    """
    n = TripPlannerNodes(llm or get_chat_model(), today)
    g = StateGraph(TripState)

    for name in ["parse_request", "research_flights", "research_hotels", "research_guide",
                 "select_options", "confirm_booking", "book", "draft_itinerary", "verify_itinerary",
                 "revise_itinerary", "review", "interpret_feedback", "ask_user", "finalize"]:
        g.add_node(name, getattr(n, name))

    g.add_edge(START, "parse_request")
    # 扇出：三个调研节点并行
    for r in ["research_flights", "research_hotels", "research_guide"]:
        g.add_edge("parse_request", r)
    # 汇合：三个都完成才进入 select_options
    g.add_edge(["research_flights", "research_hotels", "research_guide"], "select_options")

    g.add_conditional_edges("select_options", _after_select, ["confirm_booking", END])
    g.add_conditional_edges("confirm_booking", _after_confirm, ["select_options", "book", END])
    g.add_conditional_edges("book", _after_book, ["draft_itinerary", END])
    g.add_edge("draft_itinerary", "verify_itinerary")
    g.add_conditional_edges("verify_itinerary", _after_verify, ["revise_itinerary", "review"])
    g.add_edge("revise_itinerary", "verify_itinerary")
    g.add_conditional_edges("review", _after_review, ["finalize", "interpret_feedback", "review"])
    g.add_conditional_edges("interpret_feedback", _after_interpret,
                            ["finalize", "ask_user", "revise_itinerary"])
    g.add_edge("ask_user", "interpret_feedback")
    g.add_edge("finalize", END)

    return g.compile(checkpointer=checkpointer)
