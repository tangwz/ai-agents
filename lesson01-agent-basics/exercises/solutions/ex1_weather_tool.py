"""练习 1 参考答案"""

from __future__ import annotations

import json
from datetime import date as Date

from langchain_core.tools import tool

from trip_planner.mock_api import normalize_city

WEATHER = {"东京": ["晴", "小雨", "多云"], "大阪": ["多云", "晴", "小雨"], "成都": ["小雨", "多云", "晴"]}


@tool
def get_weather(city: str, date: str) -> str:
    """查询某个城市某天的天气，并给出是否建议安排室内活动。

    Args:
        city: 城市，如 "东京"
        date: 日期，格式 YYYY-MM-DD
    """
    c = normalize_city(city)
    try:
        day = Date.fromisoformat(date)
    except ValueError:
        return json.dumps({"error": f"日期格式不对：{date!r}，请用 YYYY-MM-DD"}, ensure_ascii=False)
    if c not in WEATHER:
        return json.dumps({"error": f"没有 {c} 的天气。可用城市：{'、'.join(WEATHER)}"}, ensure_ascii=False)
    weather = WEATHER[c][day.day % 3]
    return json.dumps({"city": c, "date": date, "weather": weather, "indoor_recommended": "雨" in weather},
                      ensure_ascii=False)
