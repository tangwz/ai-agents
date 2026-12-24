"""离线测试：用剧本化的假模型把每一步完整跑一遍，不需要 API Key。

    pytest -q
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date

import pytest
from fakes import ScriptedLLM
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from trip_planner import build_trip_planner, mock_api
from trip_planner.checks import check_itinerary
from trip_planner.state import (Constraint, DayPlan, FeedbackDecision, Itinerary, Revision,
                                Selection, TripRequest)

# ============================================================ 假接口


def test_search_flights_is_deterministic_and_sorted():
    a = mock_api.search_flights("Shanghai", "东京", "2027-01-15")
    b = mock_api.search_flights("上海", "东京", "2027-01-15")
    assert a == b
    prices = [f["price"] for f in a["flights"]]
    assert prices == sorted(prices)
    assert a["flights"][0]["flight_id"].endswith("-2027-01-15")


def test_search_flights_errors_are_returned_not_raised():
    assert "error" in mock_api.search_flights("上海", "巴黎", "2027-01-15")
    assert "error" in mock_api.search_flights("上海", "东京", "15/01/2027")


def test_booking_is_idempotent_and_respects_seat():
    one = mock_api.book_flight("MU523-2027-01-15", "小李", "window")
    two = mock_api.book_flight("MU523-2027-01-15", "小李", "window")
    assert one["booking_id"] == two["booking_id"]
    assert "靠窗" in one["seat"]
    assert "error" in mock_api.book_flight("XX000-2027-01-15", "小李")


def test_search_hotels_filters_stars():
    res = mock_api.search_hotels("东京", "2027-01-15", "2027-01-17", min_stars=4)
    assert res["hotels"] and all(h["stars"] >= 4 for h in res["hotels"])
    assert all(h["nights"] == 2 for h in res["hotels"])


# ============================================================ 第 1 步：手写 ReAct


def test_step1_react_loop_runs_tools_until_no_tool_calls():
    from step1_react_loop import react_loop

    llm = ScriptedLLM(chat=[
        AIMessage("", tool_calls=[{"id": "c1", "name": "search_flights",
                                   "args": {"origin": "上海", "destination": "东京", "date": "2027-01-15"}}]),
        AIMessage("推荐春秋航空 9C8515。"),
    ])
    assert react_loop("上海去东京", llm=llm, verbose=False) == "推荐春秋航空 9C8515。"
    # 第二次调用模型时，它能看到工具结果
    tool_msg = llm.seen_messages[1][-1]
    assert tool_msg.tool_call_id == "c1" and "9C8515" in tool_msg.content


def test_step1_stops_at_max_steps():
    from step1_react_loop import react_loop

    call = AIMessage("", tool_calls=[{"id": "c", "name": "get_city_guide", "args": {"city": "东京"}}])
    llm = ScriptedLLM(chat=[call] * 3)
    assert "最大步数" in react_loop("…", llm=llm, max_steps=3, verbose=False)


# ============================================================ 第 2 步：LangGraph 基础


def test_step2_graph_remembers_thread_history():
    from langchain_core.messages import HumanMessage
    from step2_langgraph_basics import build_agent

    llm = ScriptedLLM(chat=[
        AIMessage("", tool_calls=[{"id": "c1", "name": "search_hotels",
                                   "args": {"city": "东京", "check_in": "2027-01-15", "check_out": "2027-01-17",
                                            "min_stars": 4}}]),
        AIMessage("四星推荐新宿樱庭酒店。"),
        AIMessage("五星推荐银座丸之内大酒店。"),
    ])
    app = build_agent(llm=llm, checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": "t"}}
    app.invoke({"messages": [HumanMessage("东京四星酒店")]}, config)
    app.invoke({"messages": [HumanMessage("换成五星")]}, config)
    # 第二轮调用模型时，历史里有第一轮的问题和工具结果
    second_turn = llm.seen_messages[-1]
    texts = [m.content for m in second_turn]
    assert "东京四星酒店" in texts and "换成五星" in texts
    assert any(getattr(m, "name", None) == "search_hotels" for m in second_turn)


# ============================================================ 第 3 步：Trip Planner


def _request():
    return TripRequest(origin="上海", destination="东京", start_date="2027-01-15", days=3,
                       traveler_name="小李",
                       preferences={"seat": "window", "min_hotel_stars": 4, "interests": ["历史", "美食"]})


def _day(n, theme, *spots, first="上午"):
    slots = ["上午", "下午", "晚上"]
    slots = slots[slots.index(first):]
    return DayPlan(day=n, theme=theme, activities=[{"slot": slots[i], "spot_id": s} for i, s in enumerate(spots)])


def _rain_script():
    return ScriptedLLM(structured={
        "TripRequest": [_request()],
        "Selection": [Selection(outbound_flight_id="MU523-2027-01-15", return_flight_id="NH919-2027-01-17",
                                hotel_id="TYO-SHJ-01", reason="早到晚走，四星评分高")],
        "Itinerary": [Itinerary(days=[
            _day(1, "浅草", "tyo-sensoji", "tyo-skytree", first="下午"),  # 12:25 落地
            _day(2, "原宿涩谷", "tyo-meiji", "tyo-shibuya"),
            _day(3, "筑地", "tyo-tsukiji"),
        ])],
        "FeedbackDecision": [
            FeedbackDecision(action="ask", question="第 2 天全换室内，还是和第 3 天对调？",
                             new_constraints=[Constraint(day=2, rule="indoor_only", reason="第2天下雨")]),
            FeedbackDecision(action="replan", change_request="第 2 天换成室内景点", days_to_change=[2]),
        ],
        "Revision": [
            # 第一次改得不彻底：上野公园是户外 → 校验器应该拦住并自动再修一次
            Revision(updated_days=[_day(2, "室内", "tyo-teamlab", "tyo-ueno-park")], summary="第2天改室内"),
            Revision(updated_days=[_day(2, "室内", "tyo-teamlab", "tyo-national-museum")], summary="换掉上野公园"),
        ],
    })


def _pending(app, config):
    snap = app.get_state(config)
    return snap.interrupts[0].value if snap.interrupts else None


def test_trip_planner_rain_replan_survives_restart(tmp_path):
    """完整走一遍：确认下单 → 说下雨 → agent 追问 → 回答 → 局部重排（含一次自动修复）→ 确认。
    每次回答前都重新建一个 app 实例，模拟"进程退出后用同一个 thread 接着跑"。"""
    llm = _rain_script()
    db = tmp_path / "cp.sqlite"
    config = {"configurable": {"thread_id": "trip-1"}}

    def fresh_app():
        saver = SqliteSaver(sqlite3.connect(db, check_same_thread=False))
        return build_trip_planner(llm=llm, checkpointer=saver, today=date(2026, 12, 17))

    app = fresh_app()
    app.invoke({"user_input": "2027-01-15 上海去东京 3 天"}, config)
    assert _pending(app, config)["type"] == "confirm_booking"
    assert app.get_state(config).values.get("bookings") is None  # 确认前不能下单

    app = fresh_app()
    app.invoke(Command(resume={"approved": True}), config)
    state = app.get_state(config).values
    assert _pending(app, config)["type"] == "review_itinerary"
    bookings_before = state["bookings"]
    day1, day3 = state["itinerary"][0], state["itinerary"][2]
    assert "靠窗" in bookings_before["outbound"]["seat"]

    app = fresh_app()
    app.invoke(Command(resume={"approved": False, "feedback": "第二天下雨了"}), config)
    q = _pending(app, config)
    assert q["type"] == "question" and "对调" in q["text"]

    app = fresh_app()
    app.invoke(Command(resume={"answer": "全换室内"}), config)
    assert _pending(app, config)["type"] == "review_itinerary"
    state = app.get_state(config).values
    assert state["violations"] == []
    assert state["revision"] == 2                  # 一次按反馈改 + 一次自动修复
    assert state["constraints"] == [{"day": 2, "rule": "indoor_only", "reason": "第2天下雨"}]
    assert [a["spot_id"] for a in state["itinerary"][1]["activities"]] == ["tyo-teamlab", "tyo-national-museum"]
    assert state["itinerary"][0] == day1 and state["itinerary"][2] == day3   # 其它天没动
    assert state["bookings"] == bookings_before                              # 已下的单没动

    app = fresh_app()
    app.invoke(Command(resume={"approved": True}), config)
    final = app.get_state(config).values
    assert final["status"] == "approved" and "第 2 天" in final["summary"]
    assert llm.remaining() == {}  # 剧本刚好用完：没有多调模型


def test_trip_planner_cancel_before_booking():
    llm = _rain_script()
    app = build_trip_planner(llm=llm, checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": "t"}}
    app.invoke({"user_input": "…"}, config)
    app.invoke(Command(resume={"approved": False, "feedback": ""}), config)
    final = app.get_state(config).values
    assert final["status"] == "cancelled" and "bookings" not in final


def test_trip_planner_accepts_structured_request_and_unknown_route():
    """第二节课会直接传结构化需求；没有的航线要优雅失败，不调模型。"""
    llm = ScriptedLLM()
    app = build_trip_planner(llm=llm, checkpointer=InMemorySaver())
    req = _request().model_copy(update={"destination": "巴黎"}).model_dump()
    out = app.invoke({"request": req}, {"configurable": {"thread_id": "t"}})
    assert out["status"] == "failed" and "巴黎" in out["summary"]
    assert llm.seen_prompts == []


def test_check_itinerary_catches_hallucinated_and_outdoor_spots():
    guide = mock_api.get_city_guide("东京")
    itin = [
        {"day": 1, "activities": [{"slot": "上午", "spot_id": "tyo-fake"}]},
        {"day": 2, "activities": [{"slot": "上午", "spot_id": "tyo-meiji"}]},
    ]
    problems = check_itinerary(itin, guide, [{"day": 2, "rule": "indoor_only", "reason": "下雨"}], days=2)
    assert any("编造" in p["text"] for p in problems) and any("明治神宫" in p["text"] for p in problems)


def test_graph_draws_without_model():
    assert "confirm_booking" in build_trip_planner(llm=object()).get_graph().draw_mermaid()


# ============================================================ 模型接入层


@pytest.fixture
def clean_env(monkeypatch):
    for k in ["LLM_PROVIDER", "LLM_MODEL", "LLM_API_KEY", "LLM_BASE_URL", "LLM_TEMPERATURE",
              "LLM_REASONING_EFFORT"]:
        monkeypatch.delenv(k, raising=False)
    return monkeypatch


def test_provider_openai_compatible_with_base_url(clean_env):
    from llm_provider import get_chat_model, structured

    clean_env.setenv("LLM_PROVIDER", "openai")
    clean_env.setenv("LLM_MODEL", "deepseek-flash")
    clean_env.setenv("LLM_REASONING_EFFORT", "none")
    clean_env.setenv("LLM_API_KEY", "sk-test")
    clean_env.setenv("LLM_BASE_URL", "https://api.deepseek.com")
    llm = get_chat_model()
    assert type(llm).__name__ == "ChatOpenAI"
    assert llm.model_name == "deepseek-flash" and llm.reasoning_effort == "none" and llm.openai_api_base == "https://api.deepseek.com"
    structured(llm, Selection)  # 走 function_calling，不报错即可


def test_blank_base_url_means_official_address(clean_env):
    """LLM_BASE_URL 留空时，不能被系统里的 *_BASE_URL 悄悄带到别的地址。"""
    from llm_provider import LLMConfig, get_chat_model

    clean_env.setenv("OPENAI_BASE_URL", "https://elsewhere.invalid/v1")
    clean_env.setenv("ANTHROPIC_BASE_URL", "https://elsewhere.invalid")
    assert "api.openai.com" in str(get_chat_model(LLMConfig("openai", "m", "k")).root_client.base_url)
    assert "api.anthropic.com" in str(get_chat_model(LLMConfig("anthropic", "m", "k"))._client.base_url)


def test_provider_anthropic(clean_env):
    from llm_provider import get_chat_model, structured

    clean_env.setenv("LLM_PROVIDER", "anthropic")
    clean_env.setenv("LLM_MODEL", "claude-sonnet-5-6")
    clean_env.setenv("LLM_API_KEY", "sk-ant-test")
    llm = get_chat_model()
    assert type(llm).__name__ == "ChatAnthropic" and llm.model == "claude-sonnet-5-6"
    # Claude 5.6 不接受"强制调用工具"，结构化输出不能带 tool_choice
    sent = structured(llm, Selection).first.kwargs
    assert "tool_choice" not in sent and sent["output_config"]["format"]["type"] == "json_schema"


def test_provider_errors_are_readable(clean_env):
    from llm_provider import LLMConfig

    with pytest.raises(RuntimeError, match="LLM_MODEL"):
        clean_env.setenv("LLM_PROVIDER", "openai")
        LLMConfig.from_env()
    clean_env.setenv("LLM_PROVIDER", "deepseek")
    clean_env.setenv("LLM_MODEL", "x")
    clean_env.setenv("LLM_API_KEY", "x")
    with pytest.raises(RuntimeError, match="LLM_BASE_URL"):
        LLMConfig.from_env()


def test_tools_return_json_strings():
    from trip_planner.tools import TOOLS_BY_NAME

    out = TOOLS_BY_NAME["get_city_guide"].invoke({"city": "大阪"})
    assert json.loads(out)["city"] == "大阪"
