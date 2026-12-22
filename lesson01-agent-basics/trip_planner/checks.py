"""确定性校验器：不靠模型自评"我改好了没"，用代码检查行程能不能走得通。

检查结果是 [{"days": [2], "text": "..."}]：
- text 给模型和人看
- days 给代码看：自动修复时只允许改这几天（见 nodes.revise_itinerary）
"""

from __future__ import annotations

from .render import spot_index

# ---- 时段：每个时段几点到几点；落地后、起飞前各留多少小时；至少剩多少小时才值得排活动 ----
SLOT_HOURS = {"上午": (9, 12), "下午": (13, 18), "晚上": (18, 22)}
HOURS_AFTER_LANDING = 2
HOURS_BEFORE_TAKEOFF = 3
MIN_HOURS_IN_SLOT = 2


def _hour(airport_time: str) -> float:
    """'NRT 12:25' → 12.42"""
    h, m = airport_time.split()[-1].split(":")
    return int(h) + int(m) / 60


def usable_slots(bookings: dict, days: int) -> dict[int, list[str]]:
    """按已订的航班算出每天哪些时段能排活动。提示词和校验器都用它，口径一致。"""
    landed = _hour(bookings["outbound"]["arrive"]) + HOURS_AFTER_LANDING
    must_leave = _hour(bookings["return"]["depart"]) - HOURS_BEFORE_TAKEOFF
    result = {}
    for day in range(1, days + 1):
        start = landed if day == 1 else 0
        end = must_leave if day == days else 24
        result[day] = [slot for slot, (a, b) in SLOT_HOURS.items()
                       if min(b, end) - max(a, start) >= MIN_HOURS_IN_SLOT]
    return result


def outdoor_spots(day_plan: dict, guide: dict) -> list[str]:
    spots = spot_index(guide)
    return [spots[a["spot_id"]]["name"] for a in day_plan["activities"]
            if a["spot_id"] in spots and not spots[a["spot_id"]]["indoor"]]


def breaks_constraint(day_plan: dict, constraint: dict, guide: dict) -> bool:
    return (constraint["rule"] == "indoor_only" and constraint["day"] == day_plan["day"]
            and bool(outdoor_spots(day_plan, guide)))


def check_itinerary(itinerary: list[dict], guide: dict, constraints: list[dict], days: int,
                    bookings: dict | None = None) -> list[dict]:
    """返回问题列表，空列表 = 通过。传了 bookings 才检查航班时间。"""
    spots = spot_index(guide)
    slots = usable_slots(bookings, days) if bookings else {}
    problems: list[dict] = []

    def add(text: str, *on_days: int) -> None:
        problems.append({"days": list(on_days), "text": text})

    if [d["day"] for d in itinerary] != list(range(1, days + 1)):
        add(f"行程天数不对：应为第 1~{days} 天，实际是 {[d['day'] for d in itinerary]}")

    seen: dict[str, int] = {}
    for d in itinerary:
        n = d["day"]
        if not d["activities"] and slots.get(n) != []:  # 航班占满了一天，空着是对的
            add(f"第 {n} 天没有安排任何活动", n)
        for a in d["activities"]:
            sid = a["spot_id"]
            if sid not in spots:
                add(f"第 {n} 天的 {sid} 不在攻略里（模型编造的景点）", n)
                continue
            if sid in seen:
                add(f"{spots[sid]['name']} 在第 {seen[sid]} 天和第 {n} 天重复安排", *sorted({seen[sid], n}))
            seen[sid] = n
            if n in slots and a["slot"] not in slots[n]:
                flight = (f"去程 {bookings['outbound']['arrive']} 落地" if n == 1
                          else f"返程 {bookings['return']['depart']} 起飞")
                add(f"第 {n} 天{a['slot']}去不了{spots[sid]['name']}（{flight}），"
                    f"可用时段：{'、'.join(slots[n]) or '无'}", n)

    for c in constraints:
        for d in itinerary:
            if breaks_constraint(d, c, guide):
                add(f"第 {c['day']} 天要求只去室内（{c['reason']}），"
                    f"但安排了户外：{'、'.join(outdoor_spots(d, guide))}", c["day"])
    return problems
