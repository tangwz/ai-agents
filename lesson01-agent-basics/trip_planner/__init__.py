"""Trip Planner：订机票 + 订酒店 + 查攻略 + 排行程，支持人工确认和中途重排。

第二节课把它当技能挂进个人 agent 时，只需要这几个入口：

    from trip_planner import build_trip_planner
    app = build_trip_planner(checkpointer=saver)
    app.invoke({"user_input": "...", "known_preferences": {"seat": "window", "min_hotel_stars": 4}},
               {"configurable": {"thread_id": "..."}})

    # 遇到 interrupt（返回值里有 "__interrupt__"）就把 payload["text"] 给用户看，
    # 拿到回答后 app.invoke(Command(resume={...}), 同一个 config) 继续：
    #   confirm_booking / review_itinerary → {"approved": True} 或 {"approved": False, "feedback": "..."}
    #   question                           → {"answer": "..."}
    # confirm_booking 可能不止问一次：确认之后涨价太多或订完了，会带着原因再问。
    # 审阅行程时没有明确 approved 也没写 feedback，会停在原地继续等，不会当成同意。

    from trip_planner import mock_api
    mock_api.search_flights("上海", "东京", "2027-01-15")   # 后台盯价格直接调这个
"""

from . import mock_api
from .graph import build_trip_planner
from .render import render_summary
from .state import Preferences, TripRequest, TripState
from .tools import TOOLS

__all__ = ["build_trip_planner", "mock_api", "render_summary", "Preferences", "TripRequest",
           "TripState", "TOOLS"]
