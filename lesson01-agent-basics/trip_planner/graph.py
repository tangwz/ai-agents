"""把节点连成图。

    parse_request
        ├─ research_flights ┐
        ├─ research_hotels  ├─ select_options ⇄ check_budget ─ confirm_booking ⏸ ─ revalidate ─ book
        └─ research_guide   ┘        ↑                               │   ↑              │       │
              ↑                      └──────────── 换方案 ───────────┘   └── 涨价太多 ──┤       │
              └──────────────────────────────── 订完了 ─────────────────────────────────┘       │
                                                                                                ↓
              finalize ←─ review ⏸ ←─ verify_itinerary ⇄ revise_itinerary              draft_itinerary
                            │                ↑                  ↑                               │
                            │                └──────────────────┼───────────────────────────────┘
                            └─→ interpret_feedback ─────────────┘
                                   ↓       ↑
                                ask_user ⏸ ┘

    ⏸ = interrupt，图在这里暂停等人；状态由 checkpointer 存着，哪怕进程退出也能接着跑。
"""

from __future__ import annotations

from datetime import date

from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy

from llm_provider import get_chat_model

from .nodes import MAX_AUTO_REPAIRS, TripPlannerNodes
from .state import TripState


RESEARCH = ["research_flights", "research_hotels", "research_guide"]

# 只读的查询失败了可以放心重试：隔 1 秒、2 秒，一共试 3 次。book 不在这里，下单不自动重试。
# retry_on 要自己写：LangGraph 默认不重试 TimeoutError。换真接口时，把所用 HTTP 库的超时、断连异常也加进来。
RESEARCH_RETRY = RetryPolicy(max_attempts=3, initial_interval=1.0, backoff_factor=2.0,
                             retry_on=(ConnectionError, TimeoutError))


def _after_select(state: TripState) -> str:
    return END if state.get("status") == "failed" else "check_budget"


def _after_budget(state: TripState) -> str:
    return "select_options" if state.get("budget_feedback") else "confirm_booking"


def _after_confirm(state: TripState) -> str:
    if state.get("status") == "cancelled":
        return END
    return "select_options" if state.get("selection_feedback") else "revalidate"


def _after_revalidate(state: TripState) -> str | list[str]:
    # 返回列表 = 同时去这几个节点，这里就是把三个调研重新并行跑一遍
    return {"ok": "book", "price": "confirm_booking", "sold_out": RESEARCH}[state["recheck"]]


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

    for name in [*RESEARCH, "revalidate"]:
        g.add_node(name, getattr(n, name), retry_policy=RESEARCH_RETRY)
    for name in ["parse_request", "select_options", "check_budget", "confirm_booking", "book", "draft_itinerary", "verify_itinerary",
                 "revise_itinerary", "review", "interpret_feedback", "ask_user", "finalize"]:
        g.add_node(name, getattr(n, name))

    g.add_edge(START, "parse_request")
    # 扇出：三个调研节点并行
    for r in RESEARCH:
        g.add_edge("parse_request", r)
    # 汇合：三个都完成才进入 select_options
    g.add_edge(RESEARCH, "select_options")

    g.add_conditional_edges("select_options", _after_select, ["check_budget", END])
    g.add_conditional_edges("check_budget", _after_budget, ["select_options", "confirm_booking"])
    g.add_conditional_edges("confirm_booking", _after_confirm, ["select_options", "revalidate", END])
    g.add_conditional_edges("revalidate", _after_revalidate, ["book", "confirm_booking", *RESEARCH])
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
