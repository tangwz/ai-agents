"""练习 1（配第 1 步）：给 agent 加一个查天气的工具

目标：体会"docstring + 参数类型 = 工具说明"，以及"出错也是一种观察结果"。
要求：
  - 返回 JSON 字符串，字段：city、date、weather、indoor_recommended（下雨为 True）
  - 城市没有、日期格式不对时，返回 {"error": "..."}，不要抛异常
验收：python exercises/ex1_weather_tool.py
"""

from __future__ import annotations

import json
from datetime import date as Date

from langchain_core.tools import tool

from trip_planner.mock_api import normalize_city

# 假天气：按"几号除以 3 的余数"取一个。例如东京 16 号：16 % 3 = 1 → 小雨
WEATHER = {"东京": ["晴", "小雨", "多云"], "大阪": ["多云", "晴", "小雨"], "成都": ["小雨", "多云", "晴"]}


@tool
def get_weather(city: str, date: str) -> str:
    """TODO：写清楚这个工具做什么、参数是什么格式"""
    raise NotImplementedError  # TODO


if __name__ == "__main__":
    import checks

    checks.run(checks.check_weather, get_weather)
    # 通过之后，可以接真模型试试（需要 .env）：
    #   from llm_provider import get_chat_model
    #   print(checks.react_loop("2027-01-16 东京适合去公园吗？", get_chat_model(), tools=[*checks.TOOLS, get_weather]))
