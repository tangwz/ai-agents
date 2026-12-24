"""课堂要用的东西：离线演示、第 2.5 步、练习的参考答案和验收。"""

from __future__ import annotations

import importlib.util
import sys
from datetime import date
from pathlib import Path

import pytest
from fakes import ScriptedLLM
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from demo import OfflineLLM, demo_date
from trip_planner import build_trip_planner

ROOT = Path(__file__).resolve().parent.parent
CONFIG = {"configurable": {"thread_id": "t"}}


def test_demo_date_is_a_future_friday():
    for today in (date(2026, 12, 22), date(2027, 1, 15), date(2028, 2, 29)):
        d = date.fromisoformat(demo_date(today))
        assert d.weekday() == 4 and 21 <= (d - today).days <= 27


# ============================================================ 第 1、2 步：工具出错


def test_step1_and_step2_both_survive_a_crashing_tool(monkeypatch):
    import step1_react_loop
    import step2_langgraph_basics as step2

    @tool
    def flaky() -> str:
        """总是超时的工具"""
        raise TimeoutError("接口超时")

    def script():
        return ScriptedLLM(chat=[AIMessage("", tool_calls=[{"id": "1", "name": "flaky", "args": {}}]), AIMessage("稍后再试")])

    llm = script()
    assert step1_react_loop.react_loop("…", llm, tools=[flaky], verbose=False) == "稍后再试"
    assert "接口超时" in llm.seen_messages[-1][-1].content

    llm = script()
    monkeypatch.setattr(step2, "TOOLS", [flaky])
    out = step2.build_agent(llm).invoke({"messages": [HumanMessage("…")]})
    assert out["messages"][-1].content == "稍后再试" and "接口超时" in out["messages"][-2].content


# ============================================================ 第 2.5 步


def _book_and_search():
    return AIMessage("", tool_calls=[
        {"id": "a", "name": "get_city_guide", "args": {"city": "东京"}},
        {"id": "b", "name": "book_flight", "args": {"flight_id": "MU523-2027-01-15", "passenger_name": "小李"}}])


@pytest.mark.parametrize("approved", [True, False])
def test_step2_5_books_only_after_approval(approved):
    from step2_5_confirm_booking import build_agent

    llm = ScriptedLLM(chat=[_book_and_search(), AIMessage("好的")])
    app = build_agent(llm, InMemorySaver())
    app.invoke({"messages": [HumanMessage("直接订")]}, CONFIG)
    pending = app.get_state(CONFIG).interrupts
    assert "book_flight" in pending[0].value["text"]
    assert not any(m.type == "tool" for m in app.get_state(CONFIG).values["messages"])  # 确认前什么都没执行

    app.invoke(Command(resume={"approved": approved, "feedback": "太贵"}), CONFIG)
    results = {m.tool_call_id: m.content for m in app.get_state(CONFIG).values["messages"] if m.type == "tool"}
    assert set(results) == {"a", "b"}                      # 每个 tool_call 都有对应的结果
    assert ("booking_id" in results["b"]) is approved
    assert approved or "太贵" in results["b"]


# ============================================================ 离线演示


def test_offline_trip_planner_full_story(tmp_path):
    """下雨 → 反问 → 重排 → 放晴 → 换回户外；每次回答前都重开一个"进程"。"""
    import sqlite3

    def go(value):
        saver = SqliteSaver(sqlite3.connect(tmp_path / "cp.sqlite", check_same_thread=False))
        app = build_trip_planner(OfflineLLM(), checkpointer=saver)
        app.invoke(value, CONFIG)
        snap = app.get_state(CONFIG)
        return snap.values, (snap.interrupts[0].value["type"] if snap.interrupts else None)

    _, kind = go({"user_input": f"{demo_date()} 从上海去东京玩 3 天"})
    assert kind == "confirm_booking"
    first, kind = go(Command(resume={"approved": True}))
    assert kind == "review_itinerary" and first["revision"] == 1      # 初版排在落地前，自动修了一次
    _, kind = go(Command(resume={"approved": False, "feedback": "第二天下雨了"}))
    assert kind == "question"
    rainy, kind = go(Command(resume={"answer": "第二天全换成室内的吧，其他天别动"}))
    assert kind == "review_itinerary" and rainy["violations"] == [] and rainy["constraints"]
    assert rainy["itinerary"][0] == first["itinerary"][0] and rainy["itinerary"][2] == first["itinerary"][2]
    sunny, _ = go(Command(resume={"approved": False, "feedback": "第二天放晴了"}))
    assert sunny["constraints"] == [] and sunny["itinerary"] == first["itinerary"]
    done, kind = go(Command(resume={"approved": True}))
    assert kind is None and done["status"] == "approved" and done["bookings"] == first["bookings"]


def test_enter_is_not_an_answer(monkeypatch):
    from step3_trip_planner import ask_human

    for kind, typed, expected in [
        ("review_itinerary", ["", "n", "第二天轻松点"], {"approved": False, "feedback": "第二天轻松点"}),
        ("review_itinerary", ["", "y"], {"approved": True}),
        ("confirm_booking", ["", "n"], {"approved": False, "feedback": ""}),
        ("question", ["", "1"], {"answer": "1"}),
    ]:
        inputs = iter(typed)
        monkeypatch.setattr("builtins.input", lambda _: next(inputs))
        assert ask_human({"type": kind, "text": ""}, None) == expected


# ============================================================ 练习


def _load(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("name, func, check", [
    ("ex1_weather_tool", "get_weather", "check_weather"),
    ("ex2_route", "route", "check_route"),
    ("ex3_day_load", "check_day_load", "check_day_load"),
])
def test_exercise_solutions_pass_and_stubs_do_not(name, func, check):
    sys.path.insert(0, str(ROOT / "exercises"))
    import checks

    results = getattr(checks, check)(getattr(_load(ROOT / "exercises" / "solutions" / f"{name}.py"), func))
    assert [text for ok, text in results if not ok] == []
    with pytest.raises(SystemExit, match="还没写"):
        checks.run(getattr(checks, check), getattr(_load(ROOT / "exercises" / f"{name}.py"), func))
