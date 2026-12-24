"""下单这一段：预算回环、下单前复核、查询失败重试。"""

from __future__ import annotations

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from test_offline import _pending, _rain_script

from demo import OfflineLLM
from trip_planner import build_trip_planner, graph, mock_api
from trip_planner.state import Selection

CONFIG = {"configurable": {"thread_id": "t"}}
CHEAP = Selection(outbound_flight_id="9C8515-2027-01-15", return_flight_id="9C8516-2027-01-17",
                  hotel_id="TYO-SHJ-01", reason="最便宜")


def _start(budget=None, selections=()):
    llm = _rain_script()
    llm.structured["TripRequest"][0].budget_cny = budget
    llm.structured["Selection"] += selections
    app = build_trip_planner(llm=llm, checkpointer=InMemorySaver())
    app.invoke({"user_input": "…"}, CONFIG)
    return app, llm


def _values(app):
    return app.get_state(CONFIG).values


def _approve(app):
    app.invoke(Command(resume={"approved": True}), CONFIG)
    return _values(app)


# ============================================================ 预算


def test_over_budget_reselects_before_asking_user():
    app, llm = _start(budget=6000, selections=[CHEAP])
    assert _values(app)["selection"]["outbound_flight_id"] == CHEAP.outbound_flight_id
    assert "超出预算" not in _pending(app, CONFIG)["text"]
    assert "超出预算" in [p for name, p in llm.seen_prompts if name == "Selection"][1]


def test_over_budget_twice_goes_to_user():
    expensive = _rain_script().structured["Selection"][0]
    app, llm = _start(budget=6000, selections=[expensive])
    assert "超出预算" in _pending(app, CONFIG)["text"] and llm.structured["Selection"] == []


def test_impossible_budget_does_not_waste_a_retry():
    app, llm = _start(budget=1000)
    assert "最便宜组合也要" in _pending(app, CONFIG)["text"]
    assert sum(name == "Selection" for name, _ in llm.seen_prompts) == 1


# ============================================================ 下单前复核


@pytest.mark.parametrize("factor, asks_again, note", [
    (1.0, False, ""), (1.03, False, ""), (1.10, False, "涨了"), (0.90, False, "省了"), (1.20, True, "")])
def test_price_change_after_approval(factor, asks_again, note):
    app, _ = _start()
    quoted = _pending(app, CONFIG)["text"]
    mock_api.simulate_market(price_factor=factor)
    state = _approve(app)
    pending = _pending(app, CONFIG)
    if asks_again:
        assert "bookings" not in state and pending["type"] == "confirm_booking"
        assert "价格变了" in pending["text"] and pending["text"] != quoted
        state = _approve(app)                       # 用户同意新价格，不会因为同一次涨价再问
    assert _pending(app, CONFIG)["type"] == "review_itinerary" and state["bookings"]
    assert note in state["price_note"] and bool(note) == bool(state["price_note"])


def test_small_rise_that_breaks_budget_asks_again():
    app, _ = _start(budget=7200)                    # 方案 ¥7190，涨 3% 就超预算
    mock_api.simulate_market(price_factor=1.03)
    state = _approve(app)
    assert "bookings" not in state and "超出了预算" in _pending(app, CONFIG)["text"]


def test_sold_out_goes_back_to_research_and_asks_again():
    app = build_trip_planner(OfflineLLM(), checkpointer=InMemorySaver())
    app.invoke({"user_input": "2027-01-15 从上海去东京"}, CONFIG)
    mock_api.simulate_market(sold_out=("MU523",))
    state = _approve(app)
    assert "bookings" not in state and "订完了" in _pending(app, CONFIG)["text"]
    assert not state["selection"]["outbound_flight_id"].startswith("MU523")
    state = _approve(app)
    assert state["bookings"]["outbound"]["flight_id"] == state["selection"]["outbound_flight_id"]
    assert state["violations"] == []


def test_partial_booking_failure_lists_what_was_booked(monkeypatch):
    app, _ = _start()
    monkeypatch.setattr(mock_api, "book_hotel", lambda *a: {"error": "酒店接口出错"})
    state = _approve(app)
    assert state["status"] == "failed" and "酒店接口出错" in state["summary"] and "FL" in state["summary"]


# ============================================================ 重试


@pytest.mark.parametrize("failures, ok", [(2, True), (3, False)])
def test_research_retries_timeouts_then_can_resume(monkeypatch, failures, ok):
    real, calls = mock_api.search_hotels, []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) <= failures:
            raise TimeoutError("接口超时")
        return real(*args, **kwargs)

    monkeypatch.setattr(mock_api, "search_hotels", flaky)
    monkeypatch.setattr(graph, "RESEARCH_RETRY", graph.RESEARCH_RETRY._replace(initial_interval=0.01, jitter=False))
    app = build_trip_planner(OfflineLLM(), checkpointer=InMemorySaver())
    if not ok:
        with pytest.raises(TimeoutError):
            app.invoke({"user_input": "…"}, CONFIG)
        app.invoke(None, CONFIG)                    # 接口恢复后从断点继续
    else:
        app.invoke({"user_input": "…"}, CONFIG)
    assert _pending(app, CONFIG)["type"] == "confirm_booking" and len(calls) == failures + 1


def test_booking_is_never_retried_automatically(monkeypatch):
    calls = []

    def timeout(*a):
        calls.append(1)
        raise TimeoutError("不知道有没有订上")

    monkeypatch.setattr(mock_api, "book_flight", timeout)
    app, _ = _start()
    with pytest.raises(TimeoutError):
        _approve(app)
    assert len(calls) == 1
