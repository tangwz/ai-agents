"""规划与收敛的保证：讲稿里说"代码保证"的每一条，这里都让假模型故意犯错来验证。"""

from __future__ import annotations

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

import pytest
from fakes import ScriptedLLM
from test_offline import _day, _pending, _rain_script

from trip_planner import build_trip_planner, mock_api
from trip_planner.checks import check_itinerary, usable_slots
from trip_planner.state import Constraint, FeedbackDecision, Itinerary, LiftedConstraint, Revision

CONFIG = {"configurable": {"thread_id": "t"}}
RAIN = Constraint(day=2, rule="indoor_only", reason="第2天下雨")


def _at_review(decisions=(), revisions=(), itinerary=None):
    """跑到第一次审阅行程的地方。"""
    llm = _rain_script()
    llm.structured["FeedbackDecision"] = list(decisions)
    llm.structured["Revision"] = list(revisions)
    if itinerary:
        llm.structured["Itinerary"] = [itinerary]
    app = build_trip_planner(llm=llm, checkpointer=InMemorySaver())
    app.invoke({"user_input": "…"}, CONFIG)
    app.invoke(Command(resume={"approved": True}), CONFIG)
    return app, llm


def _say(app, text):
    app.invoke(Command(resume={"approved": False, "feedback": text}), CONFIG)
    return app.get_state(CONFIG).values


def test_days_outside_scope_are_never_overwritten():
    app, _ = _at_review(
        [FeedbackDecision(action="replan", change_request="第2天轻松点", days_to_change=[2])],
        [Revision(updated_days=[_day(1, "乱改", "tyo-ginza", first="下午"), _day(2, "轻松", "tyo-aquarium"),
                                _day(3, "乱改", "tyo-odaiba")], summary="全改了")])
    before = app.get_state(CONFIG).values["itinerary"]
    after = _say(app, "第二天轻松点，其他天别动")["itinerary"]
    assert after[0] == before[0] and after[2] == before[2]
    assert after[1]["activities"][0]["spot_id"] == "tyo-aquarium"


def test_new_constraint_extends_scope_when_model_forgets_the_day():
    app, _ = _at_review(
        [FeedbackDecision(action="replan", change_request="第3天去水族馆", days_to_change=[3], new_constraints=[RAIN])],
        [Revision(updated_days=[_day(2, "室内", "tyo-teamlab"), _day(3, "水族馆", "tyo-aquarium")], summary="改了两天")])
    state = _say(app, "第二天下雨，第三天想去水族馆")
    assert state["decision"]["days_to_change"] == [2, 3] and state["violations"] == []


def test_activity_before_landing_is_caught_and_repaired():
    draft = Itinerary(days=[_day(1, "浅草", "tyo-sensoji"), _day(2, "原宿", "tyo-meiji"), _day(3, "筑地", "tyo-tsukiji")])
    app, llm = _at_review(itinerary=draft, revisions=[
        Revision(updated_days=[_day(1, "浅草", "tyo-sensoji", first="下午")], summary="挪到下午")])
    state = app.get_state(CONFIG).values
    assert state["violations"] == [] and state["itinerary"][0]["activities"][0]["slot"] == "下午"
    prompt = next(p for name, p in llm.seen_prompts if name == "Revision")
    assert "12:25" in prompt and "第 1 天可用时段：下午、晚上" in prompt  # 重排时模型也看得到航班时间


@pytest.mark.parametrize("arrive, depart, first, last", [
    ("NRT 12:25", "HND 18:30", ["下午", "晚上"], ["上午", "下午"]),
    ("HND 16:50", "NRT 14:00", ["晚上"], ["上午"]),
    ("HND 19:10", "HND 09:20", [], []),
])
def test_usable_slots(arrive, depart, first, last):
    slots = usable_slots({"outbound": {"arrive": arrive}, "return": {"depart": depart}}, 3)
    assert slots == {1: first, 2: ["上午", "下午", "晚上"], 3: last}


def test_empty_day_is_fine_only_when_flights_take_it():
    bookings = {"outbound": {"arrive": "HND 19:10"}, "return": {"depart": "HND 18:30"}}
    itinerary = [{"day": 1, "activities": []}, {"day": 2, "activities": []}]
    problems = check_itinerary(itinerary, mock_api.get_city_guide("东京"), [], 2, bookings)
    assert [p["days"] for p in problems] == [[2]]


def test_user_can_lift_constraint_but_model_cannot_drop_it():
    outdoor = _day(2, "原宿", "tyo-meiji")
    app, _ = _at_review(
        [FeedbackDecision(action="replan", change_request="换室内", days_to_change=[2], new_constraints=[RAIN]),
         FeedbackDecision(action="replan", change_request="换回户外", days_to_change=[2],
                          lifted_constraints=[LiftedConstraint(day=2, rule="indoor_only")])],
        [Revision(updated_days=[outdoor], summary="没改")] * 3                # 模型一直不听：1 次 + 自动修 2 次
        + [Revision(updated_days=[outdoor], summary="换回户外")])
    state = _say(app, "第二天下雨，全换室内")
    assert state["constraints"] and state["violations"]                       # 约束还在，问题交给人
    assert "仍有问题" in _pending(app, CONFIG)["text"]
    state = _say(app, "第二天放晴了")
    assert state["constraints"] == [] and state["violations"] == []
    assert any("撤销约束" in line for line in state["change_log"])


def test_review_needs_explicit_approval():
    app, _ = _at_review()
    state = _say(app, "")
    assert state["status"] != "approved" and _pending(app, CONFIG)["type"] == "review_itinerary"
    app.invoke(Command(resume={"approved": True}), CONFIG)
    assert app.get_state(CONFIG).values["status"] == "approved"


@pytest.mark.parametrize("budget, warned", [(1000, True), (100000, False), (None, False)])
def test_over_budget_is_shown_before_booking(budget, warned):
    llm = _rain_script()
    llm.structured["TripRequest"][0].budget_cny = budget
    app = build_trip_planner(llm=llm, checkpointer=InMemorySaver())
    app.invoke({"user_input": "…"}, CONFIG)
    assert ("超出预算" in _pending(app, CONFIG)["text"]) is warned


def test_malformed_model_output_retries_once_then_fails_clearly():
    good = _rain_script()
    good.structured["TripRequest"].insert(0, None)  # 第一次没按格式回答
    app = build_trip_planner(llm=good, checkpointer=InMemorySaver())
    app.invoke({"user_input": "…"}, CONFIG)
    assert _pending(app, CONFIG)["type"] == "confirm_booking"

    bad = build_trip_planner(llm=ScriptedLLM(structured={"TripRequest": [None, {"days": "三"}]}),
                             checkpointer=InMemorySaver())
    with pytest.raises(RuntimeError, match="TripRequest"):
        bad.invoke({"user_input": "…"}, CONFIG)
