"""Trip Planner 的节点。每个方法就是图里的一个节点：输入 TripState，返回要更新的字段。

节点分三类，上课时可以按颜色区分：
- LLM 节点：parse_request / select_options / draft_itinerary / interpret_feedback / revise_itinerary
  需要"判断"的地方才用模型，并且都用结构化输出，不让模型自由发挥格式。
- 确定性节点：research_* / check_budget / revalidate / book / verify_itinerary / finalize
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
from .checks import breaks_constraint, check_itinerary, usable_slots
from .render import (budget_warning, cheapest_total, render_itinerary, render_selection, render_summary,
                     selection_total)
from .state import FeedbackDecision, Itinerary, Revision, Selection, TripRequest, TripState

# ---- 收敛参数 ----
MAX_AUTO_REPAIRS = 2       # 校验不通过时，最多自动修几次；还不行就带着问题交给人
MAX_QUESTIONS = 2          # 同一条反馈最多追问几次，避免没完没了地问
MAX_SELECTION_ROUNDS = 3   # 用户对机票/酒店方案说"不行"最多几轮
MAX_BUDGET_RETRIES = 1     # 超预算时自动重选几次；还超就如实告诉用户，让人决定

# ---- 确认之后、下单之前价格变了怎么办 ----
MAX_SILENT_RISE = 0.05     # 涨幅不超过 5%：直接下单，不打扰用户
MAX_RISE = 0.15            # 5%~15%：照常下单，但要提醒；超过 15%：停下来重新确认


def trip_dates(request: dict) -> list[str]:
    start = datetime.strptime(request["start_date"], "%Y-%m-%d").date()
    return [(start + timedelta(days=i)).isoformat() for i in range(request["days"])]


def _j(data) -> str:
    return json.dumps(data, ensure_ascii=False)


class TripPlannerNodes:
    def __init__(self, llm, today: date | None = None):
        self.llm = llm
        self.today = today or date.today()

    def _ask_llm(self, schema, prompt: str):
        """要结构化输出。模型偶尔会不按格式回答，重试一次；还不行就报一个看得懂的错。"""
        error: object = "模型没有返回结构化结果"
        for _ in range(2):
            try:
                out = structured(self.llm, schema).invoke(prompt)
                if out is not None:
                    return out if isinstance(out, schema) else schema.model_validate(out)
            except ValueError as e:  # 格式不对（Pydantic 校验、输出解析）；网络错误不在这里吞掉
                error = e
        raise RuntimeError(f"模型两次都没按 {schema.__name__} 的格式回答：{error}")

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

        fb = "；".join(x for x in (state.get("selection_feedback"), state.get("budget_feedback")) if x)
        sel = self._ask_llm(Selection, prompts.SELECT_OPTIONS.format(
            request=_j(state["request"]),
            outbound=_j(fo["outbound"]),
            return_=_j(fo["return"]),
            hotels=_j([{k: h[k] for k in ("hotel_id", "name", "stars", "area", "price_per_night",
                                          "total_price", "rating", "tags")} for h in hotels]),
            feedback=f"\n上一个方案的问题：{fb}。请据此重新挑选。" if fb else "",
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
            "log": [f"选定 {sel.outbound_flight_id} / {sel.return_flight_id} / {sel.hotel_id}"
                    + (f"（{'、'.join(fixes)} ID 无效，已换成默认）" if fixes else "")],
        }

    def check_budget(self, state: TripState) -> dict:
        """预算由代码算：提示词里要求了"控制在预算内"，但模型做没做到，得算一遍才知道。"""
        over = budget_warning(state)
        if not over:
            return {"budget_feedback": "", "log": [f"预算：合计 ¥{selection_total(state)}，没有超"]}
        retries = state.get("budget_retries", 0)
        if cheapest_total(state) > state["request"]["budget_cny"] or retries >= MAX_BUDGET_RETRIES:
            return {"budget_feedback": "", "log": [f"预算：{over}，交给用户决定"]}
        return {"budget_feedback": over, "budget_retries": retries + 1, "log": [f"预算：{over}，自动重选"]}

    def confirm_booking(self, state: TripState) -> dict:
        # ⚠ 恢复执行时，这个节点会从第一行重新跑一遍，interrupt() 这次直接返回人的回答。
        #   所以 interrupt() 前面不能有副作用（比如下单），下单放在后面单独的 book 节点里。
        answer = interrupt({
            "type": "confirm_booking",
            "text": (f"⚠ {state['notice']}\n" if state.get("notice") else "")
                    + "准备下单，方案如下：\n" + render_selection(state) + "\n确认下单吗？",
        })
        if answer.get("approved"):  # 记下用户同意的是什么价：同意的是这个价，不是"多少钱都行"
            return {"selection_feedback": "", "notice": "", "quoted_total": selection_total(state),
                    "log": ["用户确认下单"]}
        fb = (answer.get("feedback") or "").strip()
        if not fb:
            return {"status": "cancelled", "summary": "用户取消了预订。", "log": ["用户取消"]}
        rounds = state.get("selection_rounds", 0) + 1
        if rounds >= MAX_SELECTION_ROUNDS:
            return {"status": "cancelled", "log": ["换方案次数已达上限，结束"],
                    "summary": f"已经换了 {MAX_SELECTION_ROUNDS} 轮方案仍未确认，先停在这里。"}
        return {"selection_feedback": fb, "selection_rounds": rounds, "budget_retries": 0, "notice": "",
                "log": [f"用户要求换方案：{fb}"]}

    def revalidate(self, state: TripState) -> dict:
        """下单前重查一遍。价格是快照，用户可能隔了一天才点确认，这时候票价早变了。"""
        fresh = {**state, **self.research_flights(state), **self.research_hotels(state)}
        snapshot = {"flight_options": fresh["flight_options"], "hotel_options": fresh["hotel_options"]}
        sel = state["selection"]
        gone = [name for name, key, picked, options in [
            ("去程航班", "flight_id", sel["outbound_flight_id"], fresh["flight_options"]["outbound"]),
            ("返程航班", "flight_id", sel["return_flight_id"], fresh["flight_options"]["return"]),
            ("酒店", "hotel_id", sel["hotel_id"], fresh["hotel_options"]),
        ] if picked not in {o[key] for o in options}]
        if gone:  # 没票了：回到调研重新来，再找用户确认新方案
            text = f"你确认的{'、'.join(gone)}刚刚订完了"
            return {"recheck": "sold_out", "notice": f"{text}，重新选了一个方案", "budget_retries": 0,
                    "log": [f"复核：{text}，回到调研"]}

        quoted, now = state["quoted_total"], selection_total(fresh)
        rise = (now - quoted) / quoted
        change = f"¥{quoted} → ¥{now}（{rise:+.1%}）"
        budget = state["request"].get("budget_cny")
        if rise > MAX_RISE or (budget and quoted <= budget < now):
            why = "超出了预算" if budget and now > budget else "涨得比较多"
            return {**snapshot, "recheck": "price", "notice": f"你确认之后价格变了：{change}，{why}",
                    "log": [f"复核：{change}，{why}，重新找用户确认"]}
        if rise == 0:
            note, log = "", "价格没变"
        elif rise < 0:
            note = log = f"价格降了：{change}，省了 ¥{quoted - now}"
        elif rise <= MAX_SILENT_RISE:
            note, log = "", f"{change}，小幅波动，直接下单"
        else:
            note = log = f"提醒：确认之后价格涨了 {change}"
        return {**snapshot, "recheck": "ok", "price_note": note, "log": [f"复核：{log}"]}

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
            done = [b["booking_id"] for b in bookings.values() if "booking_id" in b]
            return {"status": "failed", "log": errors,
                    "summary": "下单失败：" + "；".join(errors)
                               + (f"\n⚠ 这些已经订上了，需要退掉或保留：{'、'.join(done)}" if done else "")}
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

    @staticmethod
    def _schedule_text(state: TripState) -> str:
        """航班时间 + 每天可用时段。初排和重排都要给模型看，否则重排时会忘了几点落地。"""
        bk = state["bookings"]
        slots = usable_slots(bk, state["request"]["days"])
        return (f"去程 {bk['outbound']['date']} {bk['outbound']['arrive']} 到达；"
                f"返程 {bk['return']['date']} {bk['return']['depart']} 起飞\n"
                + "\n".join(f"- 第 {d} 天可用时段：{'、'.join(s) or '无（当天不排活动）'}" for d, s in slots.items()))

    def _spots_text(self, guide: dict) -> str:
        return "\n".join(
            f"- {s['spot_id']}：{s['name']}（{s['area']}，{'室内' if s['indoor'] else '户外'}，约 {s['hours']} 小时）"
            for s in guide["spots"])

    def draft_itinerary(self, state: TripState) -> dict:
        req, bk = state["request"], state["bookings"]
        itin = self._ask_llm(Itinerary, prompts.DRAFT_ITINERARY.format(
            days=req["days"], city=req["destination"],
            schedule=self._schedule_text(state),
            hotel_area=bk["hotel"]["area"],
            interests="、".join(req["preferences"]["interests"]) or "不限",
            spots=self._spots_text(state["guide"]),
            constraints=_j(state.get("constraints", [])) if state.get("constraints") else "无",
        ))
        return {"itinerary": self._day_skeleton(req, [d.model_dump() for d in itin.days]),
                "repair_attempts": 0, "change_log": ["v1：初版行程"], "log": ["初版行程已生成"]}

    def verify_itinerary(self, state: TripState) -> dict:
        problems = check_itinerary(state["itinerary"], state["guide"], state.get("constraints", []),
                                   state["request"]["days"], state["bookings"])
        return {"violations": problems,
                "log": [f"校验：{'通过' if not problems else '；'.join(p['text'] for p in problems)}"]}

    def revise_itinerary(self, state: TripState) -> dict:
        decision = state.get("decision") or {}
        violations = state.get("violations", [])
        # 这次允许改哪几天：用户提了意见就按意见的范围；自动修初版时，只改出问题的那几天
        editable = (set(decision.get("days_to_change") or [])
                    or {day for v in violations for day in v["days"]}
                    or {d["day"] for d in state["itinerary"]})
        rev = self._ask_llm(Revision, prompts.REVISE_ITINERARY.format(
            itinerary=_j(state["itinerary"]),
            interests="、".join(state["request"]["preferences"]["interests"]) or "不限",
            change_request=decision.get("change_request") or "无（只修复下面的校验问题）",
            days_to_change="、".join(f"第 {d} 天" for d in sorted(editable)),
            schedule=self._schedule_text(state),
            constraints=_j(state.get("constraints")) if state.get("constraints") else "无",
            violations="；".join(v["text"] for v in violations) or "无",
            spots=self._spots_text(state["guide"]),
        ))
        # 局部重排由代码保证：模型多返回的天直接丢掉。提示词只是"请求"，这里才是"保证"
        merged = {d["day"]: d for d in state["itinerary"]}
        changed, ignored = [], []
        for d in rev.updated_days:
            if d.day in merged and d.day in editable:
                merged[d.day] = {**d.model_dump(), "date": merged[d.day]["date"]}
                changed.append(d.day)
            else:
                ignored.append(d.day)
        version = state.get("revision", 0) + 1
        return {
            "itinerary": [merged[k] for k in sorted(merged)],
            "revision": version,
            "repair_attempts": state.get("repair_attempts", 0) + (1 if violations else 0),
            "change_log": [*state.get("change_log", []),
                           f"v{version + 1}：{rev.summary}（改了第 {'、'.join(map(str, changed)) or '无'} 天）"],
            "log": [f"第 {version + 1} 版：{rev.summary}"
                    + (f"（模型还想改第 {'、'.join(map(str, ignored))} 天，不在范围内，已忽略）" if ignored else "")],
        }

    # ============================================================ 5. 人审阅 → 理解反馈 → 追问 / 重排

    def review(self, state: TripState) -> dict:
        warn = ""
        if state.get("violations"):
            warn = "\n⚠ 自动修复了几次仍有问题，请你来定：\n" + "\n".join(v["text"] for v in state["violations"])
        answer = interrupt({
            "type": "review_itinerary",
            "text": f"行程（第 {state.get('revision', 0) + 1} 版）：\n"
                    + render_itinerary(state["itinerary"], state["guide"], state.get("constraints"))
                    + warn + "\n满意就确认；有变化（比如某天下雨）直接说。",
        })
        fb = (answer.get("feedback") or "").strip()
        if answer.get("approved"):  # 只有明确同意才算同意
            return {"status": "approved", "log": ["用户确认行程"]}
        if not fb:  # 没同意也没说要改什么：不猜，回到审阅再问一次
            return {"feedback": "", "log": ["没有收到明确的确认或意见，继续等待审阅"]}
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

        # 约束只能由用户改：这里是唯一会增删约束的地方，依据只有用户的反馈。
        # revise_itinerary 没有权限动它，所以模型没法为了"通过校验"悄悄丢掉一条约束。
        days = state["request"]["days"]
        old = state.get("constraints", [])
        lifted_keys = {(c.day, c.rule) for c in d.lifted_constraints}
        lifted = [c for c in old if (c["day"], c["rule"]) in lifted_keys]
        constraints = [c for c in old if c not in lifted]
        added = []
        for c in d.new_constraints:
            if 1 <= c.day <= days and (c.day, c.rule) not in {(x["day"], x["rule"]) for x in constraints}:
                constraints.append(c.model_dump())
                added.append(c.model_dump())

        if d.action == "replan":
            d.change_request = d.change_request or state["feedback"]
            # 定下这次的改动范围：模型列的天 + 当前行程里违反约束的天；一天都没列就当作整体调整
            scope = {n for n in d.days_to_change if 1 <= n <= days}
            scope |= {p["day"] for p in state["itinerary"] for c in constraints
                      if breaks_constraint(p, c, state["guide"])}
            d.days_to_change = sorted(scope) or list(range(1, days + 1))

        log = f"判断：{d.action}"
        if d.action == "replan":
            log += f"，只改第 {'、'.join(map(str, d.days_to_change))} 天"
        log += "".join(f"，新增约束：第 {c['day']} 天只去室内（{c['reason']}）" for c in added)
        log += "".join(f"，撤销约束：第 {c['day']} 天只去室内（{c['reason']}）" for c in lifted)
        update = {"decision": d.model_dump(), "constraints": constraints, "log": [log]}
        if lifted:
            update["change_log"] = [*state.get("change_log", []),
                                    *[f"用户撤销约束：第 {c['day']} 天只去室内（{c['reason']}）" for c in lifted]]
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
