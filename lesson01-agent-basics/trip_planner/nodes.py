"""Trip Planner 的节点。每个方法就是图里的一个节点：输入 TripState，返回要更新的字段。

节点分三类，上课时可以按颜色区分：
- LLM 节点：parse_request / select_options / draft_itinerary / interpret_feedback / revise_itinerary
  需要"判断"的地方才用模型，并且都用结构化输出，不让模型自由发挥格式。
- 确定性节点：research_* / book / verify_itinerary / finalize
  参数已经确定的调用、校验、下单，全用普通代码——更快、更稳、可测试。
- 人工节点：confirm_booking / review / ask_user
  用 interrupt() 暂停整张图，等人回答后从这里继续。
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta

from langgraph.types import interrupt

from llm_provider import structured

from . import mock_api, prompts
from .render import render_itinerary, render_selection, render_summary, spot_index
from .state import FeedbackDecision, Itinerary, Revision, Selection, TripRequest, TripState

# ---- 收敛参数 ----
MAX_AUTO_REPAIRS = 2       # 校验不通过时，最多自动修几次；还不行就带着问题交给人
MAX_QUESTIONS = 2          # 同一条反馈最多追问几次，避免没完没了地问
MAX_SELECTION_ROUNDS = 3   # 用户对机票/酒店方案说"不行"最多几轮


def trip_dates(request: dict) -> list[str]:
    start = datetime.strptime(request["start_date"], "%Y-%m-%d").date()
    return [(start + timedelta(days=i)).isoformat() for i in range(request["days"])]


def check_itinerary(itinerary: list[dict], guide: dict, constraints: list[dict], days: int) -> list[str]:
    """确定性校验器：不靠模型自评，用代码检查硬约束。返回问题列表，空列表 = 通过。"""
    spots = spot_index(guide)
    problems = []
    if [d["day"] for d in itinerary] != list(range(1, days + 1)):
        problems.append(f"行程天数不对：应为第 1~{days} 天，实际是 {[d['day'] for d in itinerary]}")
    seen: dict[str, int] = {}
    for d in itinerary:
        if not d["activities"]:
            problems.append(f"第 {d['day']} 天没有安排任何活动")
        for a in d["activities"]:
            sid = a["spot_id"]
            if sid not in spots:
                problems.append(f"第 {d['day']} 天的 {sid} 不在攻略里（模型编造的景点）")
                continue
            if sid in seen:
                problems.append(f"{spots[sid]['name']} 在第 {seen[sid]} 天和第 {d['day']} 天重复安排")
            seen[sid] = d["day"]
    by_day = {d["day"]: d for d in itinerary}
    for c in constraints:
        if c["rule"] == "indoor_only" and c["day"] in by_day:
            outdoor = [spots[a["spot_id"]]["name"] for a in by_day[c["day"]]["activities"]
                       if a["spot_id"] in spots and not spots[a["spot_id"]]["indoor"]]
            if outdoor:
                problems.append(f"第 {c['day']} 天要求只去室内（{c['reason']}），但安排了户外：{'、'.join(outdoor)}")
    return problems


def _j(data) -> str:
    return json.dumps(data, ensure_ascii=False)


class TripPlannerNodes:
    def __init__(self, llm, today: date | None = None):
        self.llm = llm
        self.today = today or date.today()

    def _ask_llm(self, schema, prompt: str):
        out = structured(self.llm, schema).invoke(prompt)
        return out if isinstance(out, schema) else schema.model_validate(out)

    # ============================================================ 1. 理解需求

    def parse_request(self, state: TripState) -> dict:
        if state.get("request"):  # 调用方（如第二节课的个人 agent）已经给了结构化需求，不用再问模型
            req = TripRequest.model_validate(state["request"])
        else:
            req = self._ask_llm(TripRequest, prompts.PARSE_REQUEST.format(
                today=self.today.isoformat(),
                known_preferences=_j(state.get("known_preferences") or {}),
                user_input=state["user_input"],
            ))
        req.origin = mock_api.normalize_city(req.origin)
        req.destination = mock_api.normalize_city(req.destination)
        p = req.preferences
        return {
            "request": req.model_dump(),
            "status": "planning",
            "constraints": [],
            "revision": 0,
            "change_log": [],
            "log": [f"需求：{req.origin}→{req.destination}，{req.start_date} 起 {req.days} 天，"
                    f"座位 {p.seat}，酒店 ≥{p.min_hotel_stars} 星，兴趣 {p.interests or '不限'}"],
        }

    # ============================================================ 2. 并行调研（三个节点同时跑）

    def research_flights(self, state: TripState) -> dict:
        req, dates = state["request"], trip_dates(state["request"])
        out = mock_api.search_flights(req["origin"], req["destination"], dates[0])
        back = mock_api.search_flights(req["destination"], req["origin"], dates[-1])
        errors = [r["error"] for r in (out, back) if "error" in r]
        return {
            "flight_options": {"outbound": out.get("flights", []), "return": back.get("flights", []),
                               "errors": errors},
            "log": [f"航班：去程 {len(out.get('flights', []))} 个，返程 {len(back.get('flights', []))} 个"
                    + (f"（{'；'.join(errors)}）" if errors else "")],
        }

    def research_hotels(self, state: TripState) -> dict:
        req, dates = state["request"], trip_dates(state["request"])
        res = mock_api.search_hotels(req["destination"], dates[0], dates[-1],
                                     min_stars=req["preferences"]["min_hotel_stars"])
        hotels = res.get("hotels", [])
        return {"hotel_options": hotels,
                "log": [f"酒店：{len(hotels)} 家符合条件" + (f"（{res['error']}）" if "error" in res else "")]}

    def research_guide(self, state: TripState) -> dict:
        res = mock_api.get_city_guide(state["request"]["destination"])
        guide = res if "error" not in res else {"spots": [], "tips": [], "error": res["error"]}
        return {"guide": guide, "log": [f"攻略：{len(guide['spots'])} 个景点"]}

    # ============================================================ 3. 选方案 → 人确认 → 下单

    def select_options(self, state: TripState) -> dict:
        fo, hotels, guide = state["flight_options"], state["hotel_options"], state["guide"]
        missing = [name for name, ok in [("去程航班", fo["outbound"]), ("返程航班", fo["return"]),
                                         ("酒店", hotels), ("攻略", guide["spots"])] if not ok]
        if missing:  # 没得选就别让模型硬选，直接结束并说明原因
            reasons = fo.get("errors", []) + ([guide["error"]] if guide.get("error") else [])
            return {"status": "failed",
                    "summary": f"没法规划：缺少{'、'.join(missing)}。{'；'.join(reasons)}",
                    "log": [f"缺少 {missing}，结束"]}

        fb = state.get("selection_feedback")
        sel = self._ask_llm(Selection, prompts.SELECT_OPTIONS.format(
            request=_j(state["request"]),
            outbound=_j(fo["outbound"]),
            return_=_j(fo["return"]),
            hotels=_j([{k: h[k] for k in ("hotel_id", "name", "stars", "area", "price_per_night",
                                          "total_price", "rating", "tags")} for h in hotels]),
            feedback=f"\n用户对上一个方案的意见：{fb}。请据此重新挑选。" if fb else "",
        ))
        # 护栏：模型给的 ID 不在候选里（幻觉），就退回到最便宜/评分最高的那个
        fixes = []
        if sel.outbound_flight_id not in {f["flight_id"] for f in fo["outbound"]}:
            sel.outbound_flight_id = fo["outbound"][0]["flight_id"]
            fixes.append("去程")
        if sel.return_flight_id not in {f["flight_id"] for f in fo["return"]}:
            sel.return_flight_id = fo["return"][0]["flight_id"]
            fixes.append("返程")
        if sel.hotel_id not in {h["hotel_id"] for h in hotels}:
            sel.hotel_id = hotels[0]["hotel_id"]
            fixes.append("酒店")
        return {
            "selection": sel.model_dump(),
            "selection_rounds": state.get("selection_rounds", 0) + 1,
            "log": [f"选定 {sel.outbound_flight_id} / {sel.return_flight_id} / {sel.hotel_id}"
                    + (f"（{'、'.join(fixes)} ID 无效，已换成默认）" if fixes else "")],
        }

    def confirm_booking(self, state: TripState) -> dict:
        # ⚠ 恢复执行时，这个节点会从第一行重新跑一遍，interrupt() 这次直接返回人的回答。
        #   所以 interrupt() 前面不能有副作用（比如下单），下单放在后面单独的 book 节点里。
        answer = interrupt({
            "type": "confirm_booking",
            "text": "准备下单，方案如下：\n" + render_selection(state) + "\n确认下单吗？",
        })
        if answer.get("approved"):
            return {"selection_feedback": "", "log": ["用户确认下单"]}
        fb = (answer.get("feedback") or "").strip()
        if not fb:
            return {"status": "cancelled", "summary": "用户取消了预订。", "log": ["用户取消"]}
        if state.get("selection_rounds", 0) >= MAX_SELECTION_ROUNDS:
            return {"status": "cancelled", "log": ["换方案次数已达上限，结束"],
                    "summary": f"已经换了 {MAX_SELECTION_ROUNDS} 轮方案仍未确认，先停在这里。"}
        return {"selection_feedback": fb, "log": [f"用户要求换方案：{fb}"]}

    def book(self, state: TripState) -> dict:
        req, sel, dates = state["request"], state["selection"], trip_dates(state["request"])
        name, seat = req["traveler_name"], req["preferences"]["seat"]
        bookings = {
            "outbound": mock_api.book_flight(sel["outbound_flight_id"], name, seat),
            "return": mock_api.book_flight(sel["return_flight_id"], name, seat),
            "hotel": mock_api.book_hotel(sel["hotel_id"], dates[0], dates[-1], name),
        }
        errors = [b["error"] for b in bookings.values() if "error" in b]
        if errors:
            return {"status": "failed", "summary": "下单失败：" + "；".join(errors), "log": errors}
        return {"bookings": bookings,
                "log": [f"已下单：{', '.join(b['booking_id'] for b in bookings.values())}"]}

    # ============================================================ 4. 排行程 → 校验（收敛循环）

    @staticmethod
    def _day_skeleton(request: dict, days: list[dict]) -> list[dict]:
        """模型只负责"排什么"，日期由代码按出发日补上，天数不对的丢掉。"""
        dates = trip_dates(request)
        by_day = {d["day"]: d for d in days if 1 <= d["day"] <= len(dates)}
        return [{**by_day.get(i + 1, {"day": i + 1, "theme": "待安排", "activities": []}), "date": dt}
                for i, dt in enumerate(dates)]

    def _spots_text(self, guide: dict) -> str:
        return "\n".join(
            f"- {s['spot_id']}：{s['name']}（{s['area']}，{'室内' if s['indoor'] else '户外'}，约 {s['hours']} 小时）"
            for s in guide["spots"])

    def draft_itinerary(self, state: TripState) -> dict:
        req, bk = state["request"], state["bookings"]
        itin = self._ask_llm(Itinerary, prompts.DRAFT_ITINERARY.format(
            days=req["days"], city=req["destination"],
            outbound_arrive=f"{bk['outbound']['date']} {bk['outbound']['arrive']}",
            return_depart=f"{bk['return']['date']} {bk['return']['depart']}",
            hotel_area=bk["hotel"]["area"],
            interests="、".join(req["preferences"]["interests"]) or "不限",
            spots=self._spots_text(state["guide"]),
            constraints=_j(state.get("constraints", [])) if state.get("constraints") else "无",
        ))
        return {"itinerary": self._day_skeleton(req, [d.model_dump() for d in itin.days]),
                "repair_attempts": 0, "change_log": ["v1：初版行程"], "log": ["初版行程已生成"]}

    def verify_itinerary(self, state: TripState) -> dict:
        problems = check_itinerary(state["itinerary"], state["guide"], state.get("constraints", []),
                                   state["request"]["days"])
        return {"violations": problems,
                "log": [f"校验：{'通过' if not problems else '；'.join(problems)}"]}

    def revise_itinerary(self, state: TripState) -> dict:
        decision = state.get("decision") or {}
        violations = state.get("violations", [])
        rev = self._ask_llm(Revision, prompts.REVISE_ITINERARY.format(
            itinerary=_j(state["itinerary"]),
            change_request=decision.get("change_request") or "无（只修复下面的校验问题）",
            days_to_change=decision.get("days_to_change") or "按需",
            constraints=_j(state.get("constraints")) if state.get("constraints") else "无",
            violations="；".join(violations) or "无",
            spots=self._spots_text(state["guide"]),
        ))
        # 局部重排：只替换模型返回的那几天，其余天、以及已经下的单都不动
        merged = {d["day"]: d for d in state["itinerary"]}
        changed = []
        for d in rev.updated_days:
            if d.day in merged:
                merged[d.day] = {**d.model_dump(), "date": merged[d.day]["date"]}
                changed.append(d.day)
        version = state.get("revision", 0) + 1
        return {
            "itinerary": [merged[k] for k in sorted(merged)],
            "revision": version,
            "repair_attempts": state.get("repair_attempts", 0) + (1 if violations else 0),
            "change_log": [*state.get("change_log", []),
                           f"v{version + 1}：{rev.summary}（改了第 {'、'.join(map(str, changed)) or '无'} 天）"],
            "log": [f"第 {version + 1} 版：{rev.summary}"],
        }

    # ============================================================ 5. 人审阅 → 理解反馈 → 追问 / 重排

    def review(self, state: TripState) -> dict:
        warn = ""
        if state.get("violations"):
            warn = "\n⚠ 自动修复了几次仍有问题，请你来定：\n" + "\n".join(state["violations"])
        answer = interrupt({
            "type": "review_itinerary",
            "text": f"行程（第 {state.get('revision', 0) + 1} 版）：\n"
                    + render_itinerary(state["itinerary"], state["guide"], state.get("constraints"))
                    + warn + "\n满意就确认；有变化（比如某天下雨）直接说。",
        })
        fb = (answer.get("feedback") or "").strip()
        if answer.get("approved") or not fb:
            return {"status": "approved", "log": ["用户确认行程"]}
        return {"feedback": fb, "clarifications": [], "log": [f"用户反馈：{fb}"]}

    def interpret_feedback(self, state: TripState) -> dict:
        clar = state.get("clarifications", [])
        d = self._ask_llm(FeedbackDecision, prompts.INTERPRET_FEEDBACK.format(
            itinerary=render_itinerary(state["itinerary"], state["guide"], state.get("constraints")),
            constraints=_j(state.get("constraints")) if state.get("constraints") else "无",
            feedback=state["feedback"],
            clarifications=_j(clar) if clar else "无",
            max_questions=MAX_QUESTIONS,
        ))
        if d.action == "ask" and (len(clar) >= MAX_QUESTIONS or not d.question):
            # 收敛：问够了就别再问，带着已知信息去改
            d.action = "replan"
            d.change_request = d.change_request or state["feedback"] + "；" + "；".join(c["a"] for c in clar)

        # 约束只增不减：同一天同一规则只留一条
        days = state["request"]["days"]
        constraints = list(state.get("constraints", []))
        keys = {(c["day"], c["rule"]) for c in constraints}
        for c in d.new_constraints:
            if 1 <= c.day <= days and (c.day, c.rule) not in keys:
                constraints.append(c.model_dump())
                keys.add((c.day, c.rule))

        update = {"decision": d.model_dump(), "constraints": constraints,
                  "log": [f"判断：{d.action}" + (f"，新增约束 {[c.model_dump() for c in d.new_constraints]}"
                                                  if d.new_constraints else "")]}
        if d.action == "approve":
            update["status"] = "approved"
        if d.action == "replan":  # 有了新的人工输入，自动修复计数清零
            update |= {"repair_attempts": 0, "violations": []}
        return update

    def ask_user(self, state: TripState) -> dict:
        q = state["decision"]["question"]
        answer = interrupt({"type": "question", "text": q})
        a = (answer.get("answer") if isinstance(answer, dict) else str(answer)) or ""
        return {"clarifications": [*state.get("clarifications", []), {"q": q, "a": a}],
                "log": [f"追问：{q} → {a}"]}

    # ============================================================ 6. 收尾

    def finalize(self, state: TripState) -> dict:
        return {"status": "approved", "summary": render_summary(state), "log": ["行程已确认"]}
