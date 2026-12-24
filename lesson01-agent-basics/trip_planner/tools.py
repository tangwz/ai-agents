"""给模型用的工具：三类（机票、酒店、攻略），五个函数。

几段代码用的都是这一份 TOOLS：
- 第 1 步手写 ReAct：model.bind_tools(TOOLS)，自己按名字分发调用
- 第 2 步 LangGraph：ToolNode(TOOLS) 替我们做分发
- 第 3 步 Trip Planner：节点直接调 mock_api（参数已经确定，不用让模型再"决定"一次）

docstring 和参数注解会被转成工具说明发给模型，写清楚 = 模型调得准。
工具返回 JSON 字符串：模型读到的就是这段文本（ReAct 里的 Observation）。
"""

from __future__ import annotations

import json
from typing import Literal

from langchain_core.tools import tool

from . import mock_api


def _json(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False)


@tool
def search_flights(origin: str, destination: str, date: str) -> str:
    """查询某天从 origin 飞到 destination 的航班，按价格从低到高返回。

    Args:
        origin: 出发城市，如 "上海"
        destination: 到达城市，如 "东京"
        date: 出发日期，格式 YYYY-MM-DD
    """
    return _json(mock_api.search_flights(origin, destination, date))


@tool
def book_flight(flight_id: str, passenger_name: str,
                seat_preference: Literal["window", "aisle", "any"] = "any") -> str:
    """预订航班（会真的下单）。flight_id 必须来自 search_flights 的结果。

    Args:
        flight_id: 航班 ID，形如 "MU523-2027-01-15"
        passenger_name: 乘机人姓名
        seat_preference: 座位偏好：window 靠窗 / aisle 靠过道 / any 不限
    """
    return _json(mock_api.book_flight(flight_id, passenger_name, seat_preference))


@tool
def search_hotels(city: str, check_in: str, check_out: str, min_stars: int = 0,
                  max_price_per_night: int | None = None) -> str:
    """查询城市里的酒店，按评分从高到低返回，带总价。

    Args:
        city: 城市，如 "东京"
        check_in: 入住日期 YYYY-MM-DD
        check_out: 退房日期 YYYY-MM-DD
        min_stars: 最低星级，0 表示不限
        max_price_per_night: 每晚最高价（人民币），不限就不传
    """
    return _json(mock_api.search_hotels(city, check_in, check_out, min_stars, max_price_per_night))


@tool
def book_hotel(hotel_id: str, check_in: str, check_out: str, guest_name: str) -> str:
    """预订酒店（会真的下单）。hotel_id 必须来自 search_hotels 的结果。

    Args:
        hotel_id: 酒店 ID，如 "TYO-SHJ-01"
        check_in: 入住日期 YYYY-MM-DD
        check_out: 退房日期 YYYY-MM-DD
        guest_name: 入住人姓名
    """
    return _json(mock_api.book_hotel(hotel_id, check_in, check_out, guest_name))


@tool
def get_city_guide(city: str) -> str:
    """查城市攻略：景点列表（含是否室内、建议游玩时长）和当地小贴士。

    Args:
        city: 城市，如 "东京"
    """
    return _json(mock_api.get_city_guide(city))


TOOLS = [search_flights, book_flight, search_hotels, book_hotel, get_city_guide]
TOOLS_BY_NAME = {t.name: t for t in TOOLS}

# 有副作用（会下单）的工具。第 1、2 步里模型可以直接调它们，没人拦；
# 第 2.5 步按这个名单，在执行前用 interrupt 停下来等人确认。
SIDE_EFFECT_TOOLS = {"book_flight", "book_hotel"}
