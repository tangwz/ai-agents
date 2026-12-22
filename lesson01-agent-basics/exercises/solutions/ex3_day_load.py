"""练习 3 参考答案"""

from __future__ import annotations

from trip_planner.render import spot_index


def check_day_load(itinerary: list[dict], guide: dict, max_hours: float = 8) -> list[dict]:
    spots = spot_index(guide)
    problems = []
    for d in itinerary:
        total = sum(spots[a["spot_id"]]["hours"] for a in d["activities"] if a["spot_id"] in spots)
        if total > max_hours:
            problems.append({"days": [d["day"]],
                             "text": f"第 {d['day']} 天排太满：一共 {total} 小时，上限 {max_hours} 小时"})
    return problems
