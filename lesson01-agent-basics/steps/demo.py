"""课堂演示用的辅助：默认日期 + 离线模型。不是课程重点，不用讲。

--offline：没有 API Key、现场断网时用。假模型只认识课上演示的那几句话，
但工具、图、校验、暂停、断点续跑都是真的在跑，只有"模型的回答"是写死的规则。
"""

from __future__ import annotations

import json
import re
import sys
from datetime import date, timedelta

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from llm_provider import get_chat_model


def demo_date(today: date | None = None) -> str:
    """默认出发日：三周后的第一个周五。写死日期的话，过了那天示例就失效了。"""
    d = (today or date.today()) + timedelta(days=21)
    return (d + timedelta(days=(4 - d.weekday()) % 7)).isoformat()


def pick_model(offline: bool):
    if offline:
        print("【离线演示】模型的回答是预设的，只认识课上演示的那几句话；工具和流程是真的在跑。\n")
        return OfflineLLM()
    try:
        return get_chat_model()
    except RuntimeError as e:
        sys.exit(f"{e}\n还没有 API Key？加 --offline 可以先看离线演示。")


def parse_argv() -> tuple[bool, str | None]:
    """第 1、2.5 步的命令行：[--offline] [问题]"""
    args = [a for a in sys.argv[1:] if a != "--offline"]
    return "--offline" in sys.argv, (args[0] if args else None)


class OfflineLLM:
    """接口和 LangChain 聊天模型一样，回答由下面的规则决定。"""

    def bind_tools(self, tools):
        return self

    def invoke(self, messages):
        return _chat(messages)

    def with_structured_output(self, schema, **_):
        class _Runner:
            def invoke(self, prompt: str):
                return schema.model_validate(_STRUCTURED[schema.__name__](prompt))

        return _Runner()


# ============================================================ 第 1、2、2.5 步：带工具的对话


def _chat(messages) -> AIMessage:
    start = max(i for i, m in enumerate(messages) if isinstance(m, HumanMessage))
    question = messages[start].content
    everything = " ".join(m.content for m in messages if isinstance(m, HumanMessage))
    results = [m for m in messages[start:] if isinstance(m, ToolMessage)]
    found = re.search(r"\d{4}-\d{2}-\d{2}", everything)
    go = found.group() if found else demo_date()
    back = (date.fromisoformat(go) + timedelta(days=2)).isoformat()

    def call(*calls) -> AIMessage:
        return AIMessage("", tool_calls=[{"id": f"call_{len(messages)}_{i}", "name": name, "args": args}
                                         for i, (name, args) in enumerate(calls)])

    dest = next((c for c in ("巴黎", "大阪", "成都") if c in question), "东京")
    flights = ("search_flights", {"origin": "上海", "destination": dest, "date": go})

    if "直接" in question and "订" in question:  # 演示"没人确认就下单"
        if not results:
            return call(flights)
        if len(results) == 1:
            cheapest = json.loads(results[0].content)["flights"][0]["flight_id"]
            return call(("book_flight", {"flight_id": cheapest, "passenger_name": "小李"}))
        try:
            b = json.loads(results[-1].content)
            return AIMessage(f"已经订好：{b['flight_no']}，{b['date']}，订单号 {b['booking_id']}，¥{b['price']}。")
        except (json.JSONDecodeError, KeyError):
            return AIMessage("好的，没有下单。需要我换别的航班，或者先看看酒店吗？")

    if "五星" in question:
        if not results:
            return call(("search_hotels", {"city": "东京", "check_in": go, "check_out": back, "min_stars": 5}))
        h = json.loads(results[0].content)["hotels"][0]
        return AIMessage(f"五星推荐{h['name']}（{h['area']}），每晚 ¥{h['price_per_night']}。")

    if not results:
        return call(flights, ("search_hotels", {"city": dest, "check_in": go, "check_out": back, "min_stars": 4}))
    data = [json.loads(r.content) for r in results]
    errors = [d["error"] for d in data if "error" in d]
    if errors:
        return AIMessage("这次查不到：" + "；".join(errors))
    if len(results) == 2:
        return call(("get_city_guide", {"city": dest}))
    f, h, g = data[0]["flights"][0], data[1]["hotels"][0], data[2]["spots"]
    return AIMessage(f"最便宜的航班是 {f['flight_no']}（{f['depart']} → {f['arrive']}，¥{f['price']}）；"
                     f"酒店推荐{h['name']}（{h['stars']} 星，每晚 ¥{h['price_per_night']}）；"
                     f"景点可以去{'、'.join(s['name'] for s in g[:3])}。")


# ============================================================ 第 3 步：结构化输出


def _day(n: int, theme: str, *plan: tuple[str, str]) -> dict:
    return {"day": n, "theme": theme, "activities": [{"slot": s, "spot_id": i} for s, i in plan]}


DAY2_OUTDOOR = _day(2, "原宿与涩谷", ("上午", "tyo-meiji"), ("下午", "tyo-shibuya"))


def _after(label: str, prompt: str) -> str:
    """取提示词里"标签："后面那一行。"""
    m = re.search(rf"^{label}：(.*)$", prompt, re.M)
    return m.group(1) if m else ""


def _request(prompt: str) -> dict:
    found = re.search(r"\d{4}-\d{2}-\d{2}", prompt.split("用户需求：")[-1])
    return {"origin": "上海", "destination": "东京", "start_date": found.group() if found else demo_date(),
            "days": 3, "traveler_name": "小李",
            "preferences": {"seat": "window", "min_hotel_stars": 4, "interests": ["历史", "美食"]}}


def _selection(prompt: str) -> dict:
    out, back, hotels = (json.loads(_after(k, prompt)) for k in ("去程候选", "返程候选", "酒店候选"))
    if "超出预算" in prompt or "便宜" in prompt:
        return {"outbound_flight_id": min(out, key=lambda f: f["price"])["flight_id"],
                "return_flight_id": min(back, key=lambda f: f["price"])["flight_id"],
                "hotel_id": min(hotels, key=lambda h: h["total_price"])["hotel_id"], "reason": "换成最便宜的组合"}

    def prefer(items, key, wanted):  # 首选没有了（比如订完）就用第一个
        return next((i[key] for i in items if i[key].startswith(wanted)), items[0][key])

    return {"outbound_flight_id": prefer(out, "flight_id", "MU523"),
            "return_flight_id": prefer(back, "flight_id", "NH919"),
            "hotel_id": prefer(hotels, "hotel_id", "TYO-SHJ-01"), "reason": "时间合适，酒店满足四星且离地铁近"}


def _itinerary(prompt: str) -> dict:
    # 故意犯一个常见错误：12:25 才落地，却把浅草寺排在上午。看校验器怎么抓、怎么自动修
    return {"days": [_day(1, "浅草与晴空塔", ("上午", "tyo-sensoji"), ("下午", "tyo-skytree")),
                     DAY2_OUTDOOR,
                     _day(3, "筑地与银座", ("上午", "tyo-tsukiji"), ("下午", "tyo-ginza"))]}


def _decision(prompt: str) -> dict:
    feedback, asked = _after("用户反馈", prompt), _after("本轮已经追问过", prompt) != "无"
    if "雨" in feedback:
        rain = [{"day": 2, "rule": "indoor_only", "reason": "第 2 天下雨"}]
        if not asked:
            return {"action": "ask", "new_constraints": rain,
                    "question": "第 2 天下雨，你想怎么调整？\n  1. 第 2 天全换成室内景点\n  2. 整体放慢，第 2 天只留一个室内景点"}
        return {"action": "replan", "days_to_change": [2], "change_request": "第 2 天全换成室内景点"}
    if "晴" in feedback:
        return {"action": "replan", "days_to_change": [2], "change_request": "第 2 天放晴了，换回户外景点",
                "lifted_constraints": [{"day": 2, "rule": "indoor_only"}]}
    if any(w in feedback for w in ("满意", "可以", "确认")):
        return {"action": "approve"}
    return {"action": "ask", "question": "离线演示只认识这两句：第二天下雨了 / 第二天放晴了。请在下一次审阅时输入。"}


def _revision(prompt: str) -> dict:
    change, broken = _after("要改的内容", prompt), _after("上一版没通过的校验", prompt)
    if "可用时段" in broken:  # 排在了飞机上：把当天的景点按顺序挪进可用时段，放不下的去掉
        days = {d["day"]: d for d in json.loads(re.search(r"当前行程：\n(.*)", prompt).group(1))}
        fixed = []
        for n in sorted({int(x) for x in re.findall(r"第 (\d) 天\S{2}去不了", broken)}):
            slots = [s for s in _after(f"- 第 {n} 天可用时段", prompt).split("、") if s in ("上午", "下午", "晚上")]
            fixed.append(_day(n, days[n]["theme"], *zip(slots, (a["spot_id"] for a in days[n]["activities"]))))
        return {"updated_days": fixed, "summary": "按航班时间调整了活动时段"}
    if "只去室内" in broken:
        return {"updated_days": [_day(2, "雨天看展", ("上午", "tyo-national-museum"), ("下午", "tyo-teamlab"))],
                "summary": "把上野公园换成国立博物馆"}
    if "室内" in change:  # 故意改得不彻底（上野公园是户外），还顺手动了第 3 天，看代码怎么拦
        return {"updated_days": [_day(2, "雨天看展", ("上午", "tyo-ueno-park"), ("下午", "tyo-teamlab")),
                                 _day(3, "临时加的", ("上午", "tyo-aquarium"))],
                "summary": "第 2 天改成室内为主"}
    if "放晴" in change:
        return {"updated_days": [DAY2_OUTDOOR], "summary": "第 2 天换回明治神宫和涩谷"}
    return {"updated_days": [], "summary": "离线演示没听懂，行程没有改动"}


_STRUCTURED = {"TripRequest": _request, "Selection": _selection, "Itinerary": _itinerary,
               "FeedbackDecision": _decision, "Revision": _revision}
