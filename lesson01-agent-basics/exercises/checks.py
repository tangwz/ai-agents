"""练习的自动验收，离线运行，不需要 API Key。学员不用改这个文件。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from langchain_core.messages import AIMessage
from langgraph.graph import END

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "steps"))

from step1_react_loop import react_loop  # noqa: E402

from trip_planner import mock_api  # noqa: E402
from trip_planner.tools import TOOLS  # noqa: E402

Result = tuple[bool, str]


def run(check, answer) -> None:
    try:
        results = check(answer)
    except NotImplementedError:
        sys.exit("还没写：把 TODO 的部分补上再运行。")
    except Exception as e:
        sys.exit(f"❌ 运行时出错：{type(e).__name__}: {e}")
    for ok, text in results:
        print("✅" if ok else "❌", text)
    if not all(ok for ok, _ in results):
        sys.exit(1)
    print("\n全部通过。")


# ============================================================ 练习 1


def check_weather(tool) -> list[Result]:
    rainy = json.loads(tool.invoke({"city": "东京", "date": "2027-01-16"}))
    sunny = json.loads(tool.invoke({"city": "东京", "date": "2027-01-15"}))

    class _FakeModel:  # 第一次要求查天气，第二次把工具结果原样说出来
        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            if messages[-1].type == "tool":
                return AIMessage(messages[-1].content)
            return AIMessage("", tool_calls=[{"id": "w", "name": "get_weather",
                                              "args": {"city": "东京", "date": "2027-01-16"}}])

    said = react_loop("后天东京天气怎么样", _FakeModel(), tools=[*TOOLS, tool], verbose=False)
    return [
        (tool.name == "get_weather", "工具名是 get_weather"),
        ("TODO" not in tool.description and len(tool.description) >= 10, "docstring 写清楚了（模型靠它决定什么时候调）"),
        (rainy.get("weather") == "小雨" and rainy.get("indoor_recommended") is True, "下雨天建议室内"),
        (sunny.get("weather") == "晴" and sunny.get("indoor_recommended") is False, "晴天不建议室内"),
        ("error" in json.loads(tool.invoke({"city": "巴黎", "date": "2027-01-16"})), "没有的城市返回 error，不抛异常"),
        ("error" in json.loads(tool.invoke({"city": "东京", "date": "明天"})), "日期格式不对返回 error，不抛异常"),
        ("小雨" in said, "挂进第 1 步的 react_loop 能用"),
    ]


# ============================================================ 练习 2


def check_route(route) -> list[Result]:
    def go(*names: str) -> str:
        calls = [{"id": str(i), "name": n, "args": {}} for i, n in enumerate(names)]
        return route({"messages": [AIMessage("好的", tool_calls=calls)]})

    return [
        (go() == END, "没有工具调用 → 结束"),
        (go("search_flights") == "tools", "只查询 → tools"),
        (go("book_hotel") == "confirm", "要下单 → confirm"),
        (go("search_hotels", "book_flight") == "confirm", "一次调多个，其中有下单 → confirm"),
    ]


# ============================================================ 练习 3


def check_day_load(check) -> list[Result]:
    guide = mock_api.get_city_guide("东京")

    def day(n: int, *spots: str) -> dict:
        return {"day": n, "activities": [{"slot": "上午", "spot_id": s} for s in spots]}

    light = day(1, "tyo-sensoji", "tyo-skytree")                                    # 4.5 小时
    exact = day(2, "tyo-teamlab", "tyo-national-museum", "tyo-ginza")               # 正好 8 小时
    heavy = day(3, "tyo-teamlab", "tyo-national-museum", "tyo-ginza", "tyo-meiji")  # 9.5 小时
    problems = check([light, exact, heavy], guide)
    return [
        (check([light], guide) == [], "轻松的一天没有问题"),
        (check([exact], guide) == [], "正好 8 小时不算超"),
        ([p["days"] for p in problems] == [[3]], "只报超时的第 3 天，days 填对（自动修复靠它决定改哪天）"),
        (bool(problems) and "9.5" in problems[0]["text"], "text 里说清楚一共几小时（模型靠它知道要减多少）"),
        (check([day(1, "tyo-fake")], guide) == [], "攻略里没有的景点跳过，不报错（那是另一条规则的事）"),
    ]
