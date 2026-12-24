"""Trip Planner 的数据结构。

两类东西分开放：
- Pydantic 模型：约束 LLM 的结构化输出（模型必须按这个格式回答）
- TripState：图里流动、会被 checkpoint 存下来的状态。只放 dict / list / str 这类纯数据，
  这样存到 SQLite、换进程恢复都不会有序列化问题。
"""

from __future__ import annotations

import operator
from typing import Annotated, Literal, TypedDict

from pydantic import BaseModel, Field

# ============================================================ LLM 结构化输出


class Preferences(BaseModel):
    seat: Literal["window", "aisle", "any"] = Field("any", description="座位偏好")
    min_hotel_stars: int = Field(0, description="酒店最低星级，0 表示不限")
    interests: list[str] = Field(default_factory=list, description="兴趣，如 历史、美食、购物")


class TripRequest(BaseModel):
    origin: str = Field(description="出发城市")
    destination: str = Field(description="目的地城市")
    start_date: str = Field(description="出发日期 YYYY-MM-DD")
    days: int = Field(ge=2, le=10, description="一共几天（含出发和返程当天，至少 2 天）")
    traveler_name: str = Field("旅客", description="出行人姓名，用于下单")
    budget_cny: int | None = Field(None, description="总预算（人民币），没说就为空")
    preferences: Preferences = Field(default_factory=Preferences)


class Selection(BaseModel):
    outbound_flight_id: str = Field(description="去程 flight_id，必须来自候选列表")
    return_flight_id: str = Field(description="返程 flight_id，必须来自候选列表")
    hotel_id: str = Field(description="酒店 hotel_id，必须来自候选列表")
    reason: str = Field(description="一两句话说明为什么这么选")


class Activity(BaseModel):
    slot: Literal["上午", "下午", "晚上"]
    spot_id: str = Field(description="必须来自攻略里的 spot_id")
    note: str = Field("", description="一句话安排说明")


class DayPlan(BaseModel):
    day: int = Field(description="第几天，从 1 开始")
    theme: str = Field(description="当天主题，几个字")
    activities: list[Activity]


class Itinerary(BaseModel):
    days: list[DayPlan]


class Constraint(BaseModel):
    """硬约束：加上之后每一版行程都必须满足。只有用户能撤销，模型重排时不能悄悄丢掉。"""

    day: int
    rule: Literal["indoor_only"] = Field(description="indoor_only = 当天只能安排室内景点")
    reason: str = Field(description="为什么加这条，如 第2天下雨")


class LiftedConstraint(BaseModel):
    day: int
    rule: Literal["indoor_only"]


class FeedbackDecision(BaseModel):
    action: Literal["approve", "replan", "ask"] = Field(
        description="approve=用户满意；replan=信息够了，去改行程；ask=信息不够，先问用户"
    )
    question: str | None = Field(None, description="action=ask 时要问用户的问题，带 2~3 个选项")
    change_request: str = Field("", description="action=replan 时，对行程要怎么改的明确描述")
    days_to_change: list[int] = Field(default_factory=list, description="需要改动的天，要列全；没列的天不会被改动")
    new_constraints: list[Constraint] = Field(default_factory=list)
    lifted_constraints: list[LiftedConstraint] = Field(
        default_factory=list, description="用户明确说不再需要的已有约束，如 第2天放晴了")


class Revision(BaseModel):
    updated_days: list[DayPlan] = Field(description="只返回改动过的那几天")
    summary: str = Field(description="一句话说明改了什么")


# ============================================================ 图的状态


class TripState(TypedDict, total=False):
    # 状态里有两类数据，处理方式不同：
    #   事实（用户说的日期、靠窗、约束）：写进来就不变，只有用户能改
    #   快照（航班、酒店、价格）：查询那一刻的结果，会过期。排计划可以用旧的，下单前必须重查

    # ---- 输入（事实）----
    user_input: str               # 自然语言需求
    request: dict                 # TripRequest；直接传进来就跳过解析（第二节课从记忆里组装）
    known_preferences: dict       # 已知偏好（第二节课由记忆模块提供），解析时作为默认值

    # ---- 调研结果（快照；三个节点并行写，各写各的字段）----
    flight_options: dict          # {"outbound": [...], "return": [...]}
    hotel_options: list[dict]
    guide: dict

    # ---- 选择与预订 ----
    selection: dict               # Selection
    selection_feedback: str       # 用户不同意时说的话，重新选的依据
    selection_rounds: int         # 用户否决过几次方案
    budget_feedback: str          # 超预算时系统自动给出的重选要求
    budget_retries: int           # 因为超预算自动重选了几次
    quoted_total: int             # 用户确认时看到的总价，下单前和最新价格对比
    recheck: str                  # 下单前复核的结果：ok / price / sold_out
    notice: str                   # 重新找用户确认时，先说清楚为什么又来问
    price_note: str               # 确认之后价格变了多少，写进最终总结
    bookings: dict                # {"outbound": {...}, "return": {...}, "hotel": {...}}

    # ---- 行程与收敛 ----
    itinerary: list[dict]         # [DayPlan, ...]，日期由代码补，不让模型算
    constraints: list[dict]       # [Constraint, ...]，只有用户的反馈能增删
    violations: list[dict]        # 校验器发现的问题 [{"days": [2], "text": "..."}]
    revision: int                 # 已经改了几版（版本号，人改和自动修都算）
    repair_attempts: int          # 距上次人工输入以来，自动修复了几次（收敛上限看它）
    feedback: str                 # 用户最新的一条反馈
    clarifications: list[dict]    # 本轮反馈里的追问记录 [{"q", "a"}]
    decision: dict                # FeedbackDecision
    change_log: list[str]         # 每一版改了什么

    # ---- 结果 ----
    status: str                   # planning / approved / cancelled / failed
    summary: str

    # 过程日志：并行节点都会写，用 operator.add 合并（追加）而不是覆盖
    log: Annotated[list[str], operator.add]
