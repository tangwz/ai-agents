"""假接口层：机票、酒店、攻略。

这一层就是"外部服务"。所有业务代码（工具、Trip Planner 的节点）都只调这里的函数，
返回普通的 dict。以后换真接口，只改这个文件：函数签名和返回结构保持不变，
里面把读 JSON 换成调 HTTP API 即可（见 docs/03-trip-planner.md 的「换成真接口」）。

几个刻意的设计：
- 出错时返回 {"error": "..."} 而不是抛异常：ReAct 里模型能"看到"错误并自己改参数重试。
- 预订号由输入确定性生成：同样的参数重复调用得到同一张单（幂等）。
  LangGraph 从断点恢复时节点可能重跑，幂等能避免重复下单。
"""

from __future__ import annotations

import json
import zlib
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / "data"

CITY_ALIASES = {
    "shanghai": "上海", "sha": "上海", "pvg": "上海",
    "beijing": "北京", "pek": "北京", "pkx": "北京",
    "tokyo": "东京", "tyo": "东京", "东京都": "东京",
    "osaka": "大阪", "osa": "大阪",
    "chengdu": "成都", "ctu": "成都",
}


@lru_cache(maxsize=None)
def _load(name: str) -> dict:
    with open(DATA_DIR / f"{name}.json", encoding="utf-8") as f:
        return json.load(f)


def normalize_city(name: str) -> str:
    """'Tokyo' / '东京市' / '东京' 统一成 '东京'。"""
    key = name.strip().lower().removesuffix("市")
    return CITY_ALIASES.get(key, key)


def _parse_date(value: str) -> date | None:
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d").date()
    except (ValueError, AttributeError):
        return None


def _stable_int(*parts: str) -> int:
    """确定性的"随机数"：同样输入永远得到同样结果（Python 内置 hash 每次启动都会变）。"""
    return zlib.crc32("|".join(parts).encode("utf-8"))


# 模拟"查完之后市场变了"：真接口的价格和余票随时在变，假数据要手动触发才能演示
_market: dict = {"price_factor": 1.0, "sold_out": frozenset()}


def simulate_market(price_factor: float = 1.0, sold_out: tuple[str, ...] = ()) -> None:
    """从现在起，所有价格乘以 price_factor，sold_out 里的航班号 / 酒店 ID 查不到也订不了。不传参数 = 恢复原样。"""
    _market.update(price_factor=price_factor, sold_out=frozenset(sold_out))


def _price_on(base_price: int, flight_no: str, day: date) -> int:
    weekend = 1.15 if day.weekday() >= 4 else 1.0  # 周五到周日贵 15%
    wobble = 0.9 + (_stable_int(flight_no, day.isoformat()) % 21) / 100  # 0.90 ~ 1.10
    return int(round(base_price * weekend * wobble * _market["price_factor"], -1))


def _hotels() -> list[dict]:
    return [{**h, "price_per_night": round(h["price_per_night"] * _market["price_factor"])}
            for h in _load("hotels")["hotels"] if h["hotel_id"] not in _market["sold_out"]]


# ---------------------------------------------------------------- 机票


def search_flights(origin: str, destination: str, date: str) -> dict:
    day = _parse_date(date)
    if day is None:
        return {"error": f"日期格式不对：{date!r}，请用 YYYY-MM-DD"}
    o, d = normalize_city(origin), normalize_city(destination)
    for route in _load("flights")["routes"]:
        if route["origin"] == o and route["destination"] == d:
            flights = [
                {
                    "flight_id": f"{f['flight_no']}-{day.isoformat()}",
                    "flight_no": f["flight_no"],
                    "airline": f["airline"],
                    "date": day.isoformat(),
                    "depart": f"{f['from_airport']} {f['depart']}",
                    "arrive": f"{f['to_airport']} {f['arrive']}",
                    "stops": f["stops"],
                    "price": _price_on(f["base_price"], f["flight_no"], day),
                    "currency": "CNY",
                }
                for f in route["flights"] if f["flight_no"] not in _market["sold_out"]
            ]
            return {"origin": o, "destination": d, "date": day.isoformat(),
                    "flights": sorted(flights, key=lambda x: x["price"])}
    known = sorted({f"{r['origin']}→{r['destination']}" for r in _load("flights")["routes"]})
    return {"error": f"假数据里没有 {o}→{d} 的航线。可用航线：{', '.join(known)}"}


def _find_flight(flight_id: str) -> dict | None:
    flight_no, _, day_str = flight_id.partition("-")
    day = _parse_date(day_str)
    if day is None:
        return None
    for route in _load("flights")["routes"]:
        for f in route["flights"]:
            if f["flight_no"] == flight_no and flight_no not in _market["sold_out"]:
                return {**f, "origin": route["origin"], "destination": route["destination"],
                        "date": day.isoformat(), "price": _price_on(f["base_price"], flight_no, day)}
    return None


def book_flight(flight_id: str, passenger_name: str, seat_preference: str = "any") -> dict:
    flight = _find_flight(flight_id)
    if flight is None:
        return {"error": f"找不到航班 {flight_id!r}（不存在或已售罄），flight_id 要用 search_flights 返回的值，形如 MU523-2027-01-15"}
    n = _stable_int(flight_id, passenger_name)
    row = 20 + n % 25
    letter = {"window": "A", "aisle": "C"}.get(seat_preference, "B")
    seat_desc = {"A": "靠窗", "C": "靠过道", "B": "中间"}[letter]
    return {
        "booking_id": f"FL{n % 1_000_000:06d}",
        "status": "confirmed",
        "flight_id": flight_id,
        "flight_no": flight["flight_no"],
        "route": f"{flight['origin']}→{flight['destination']}",
        "date": flight["date"],
        "depart": f"{flight['from_airport']} {flight['depart']}",
        "arrive": f"{flight['to_airport']} {flight['arrive']}",
        "passenger": passenger_name,
        "seat": f"{row}{letter}（{seat_desc}）",
        "price": flight["price"],
        "currency": "CNY",
    }


# ---------------------------------------------------------------- 酒店


def search_hotels(city: str, check_in: str, check_out: str, min_stars: int = 0,
                  max_price_per_night: int | None = None) -> dict:
    d_in, d_out = _parse_date(check_in), _parse_date(check_out)
    if d_in is None or d_out is None:
        return {"error": "日期格式不对，请用 YYYY-MM-DD"}
    nights = (d_out - d_in).days
    if nights <= 0:
        return {"error": f"退房日期 {check_out} 必须晚于入住日期 {check_in}"}
    c = normalize_city(city)
    all_in_city = [h for h in _hotels() if h["city"] == c]
    if not all_in_city:
        cities = sorted({h["city"] for h in _load("hotels")["hotels"]})
        return {"error": f"假数据里没有 {c} 的酒店。可用城市：{', '.join(cities)}"}
    hotels = [
        {**h, "nights": nights, "total_price": h["price_per_night"] * nights, "currency": "CNY"}
        for h in all_in_city
        if h["stars"] >= min_stars
        and (max_price_per_night is None or h["price_per_night"] <= max_price_per_night)
    ]
    return {"city": c, "check_in": check_in, "check_out": check_out,
            "hotels": sorted(hotels, key=lambda h: -h["rating"])}


def book_hotel(hotel_id: str, check_in: str, check_out: str, guest_name: str) -> dict:
    hotel = next((h for h in _hotels() if h["hotel_id"] == hotel_id), None)
    if hotel is None:
        return {"error": f"找不到酒店 {hotel_id!r}（不存在或已满房），hotel_id 要用 search_hotels 返回的值"}
    d_in, d_out = _parse_date(check_in), _parse_date(check_out)
    if d_in is None or d_out is None or (d_out - d_in).days <= 0:
        return {"error": "入住/退房日期不对，请用 YYYY-MM-DD，且退房晚于入住"}
    nights = (d_out - d_in).days
    n = _stable_int(hotel_id, check_in, check_out, guest_name)
    return {
        "booking_id": f"HT{n % 1_000_000:06d}",
        "status": "confirmed",
        "hotel_id": hotel_id,
        "hotel_name": hotel["name"],
        "stars": hotel["stars"],
        "area": hotel["area"],
        "check_in": check_in,
        "check_out": check_out,
        "nights": nights,
        "guest": guest_name,
        "total_price": hotel["price_per_night"] * nights,
        "currency": "CNY",
    }


# ---------------------------------------------------------------- 攻略


def get_city_guide(city: str) -> dict:
    c = normalize_city(city)
    guide = _load("guides")["guides"].get(c)
    if guide is None:
        cities = ", ".join(_load("guides")["guides"])
        return {"error": f"假数据里没有 {c} 的攻略。可用城市：{cities}"}
    return {"city": c, **guide}
