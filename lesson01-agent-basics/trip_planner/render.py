"""把状态渲染成给人看的文字。interrupt 的 payload 和最终总结都用它，CLI / 第二节课的界面直接打印即可。"""

from __future__ import annotations


def spot_index(guide: dict) -> dict[str, dict]:
    return {s["spot_id"]: s for s in guide.get("spots", [])}


def render_itinerary(itinerary: list[dict], guide: dict, constraints: list[dict] | None = None) -> str:
    spots = spot_index(guide)
    marks = {c["day"]: c["reason"] for c in constraints or []}
    lines = []
    for day in itinerary:
        flag = f"  ⚠ {marks[day['day']]}" if day["day"] in marks else ""
        lines.append(f"第 {day['day']} 天（{day.get('date', '')}）{day['theme']}{flag}")
        for a in day["activities"]:
            s = spots.get(a["spot_id"])
            name = s["name"] if s else f"未知景点 {a['spot_id']}"
            where = "" if s is None else ("室内" if s["indoor"] else "户外")
            note = f" —— {a['note']}" if a.get("note") else ""
            lines.append(f"  {a['slot']}  {name}（{where}）{note}")
    return "\n".join(lines)


def render_selection(state: dict) -> str:
    sel = state["selection"]
    outbound = _by_id(state["flight_options"]["outbound"], "flight_id", sel["outbound_flight_id"])
    back = _by_id(state["flight_options"]["return"], "flight_id", sel["return_flight_id"])
    hotel = _by_id(state["hotel_options"], "hotel_id", sel["hotel_id"])
    total = outbound["price"] + back["price"] + hotel["total_price"]
    seat = state["request"]["preferences"]["seat"]
    seat_text = {"window": "，选靠窗", "aisle": "，选靠过道"}.get(seat, "")
    return (
        f"去程  {outbound['flight_no']} {outbound['airline']}  {outbound['date']} "
        f"{outbound['depart']} → {outbound['arrive']}  ¥{outbound['price']}{seat_text}\n"
        f"返程  {back['flight_no']} {back['airline']}  {back['date']} "
        f"{back['depart']} → {back['arrive']}  ¥{back['price']}{seat_text}\n"
        f"酒店  {hotel['name']}（{hotel['stars']} 星，{hotel['area']}，评分 {hotel['rating']}）"
        f" {hotel['nights']} 晚 ¥{hotel['total_price']}\n"
        f"合计  ¥{total}\n"
        f"理由  {sel['reason']}"
    )


def render_bookings(bookings: dict) -> str:
    o, r, h = bookings["outbound"], bookings["return"], bookings["hotel"]
    return (
        f"去程 {o['flight_no']} {o['date']} 座位 {o['seat']}  订单 {o['booking_id']}\n"
        f"返程 {r['flight_no']} {r['date']} 座位 {r['seat']}  订单 {r['booking_id']}\n"
        f"酒店 {h['hotel_name']} {h['check_in']}~{h['check_out']}  订单 {h['booking_id']}"
    )


def render_summary(state: dict) -> str:
    req = state["request"]
    parts = [
        f"====== {req['origin']} → {req['destination']}，{req['days']} 天（第 {state.get('revision', 0) + 1} 版）======",
        "【预订】",
        render_bookings(state["bookings"]),
        "【行程】",
        render_itinerary(state["itinerary"], state["guide"], state.get("constraints")),
    ]
    if state.get("violations"):
        parts += ["【未解决的问题】", *state["violations"]]
    if state.get("change_log"):
        parts += ["【修改记录】", *state["change_log"]]
    tips = state["guide"].get("tips", [])
    if tips:
        parts += ["【小贴士】", *[f"- {t}" for t in tips]]
    return "\n".join(parts)


def _by_id(items: list[dict], key: str, value: str) -> dict:
    return next(i for i in items if i[key] == value)
