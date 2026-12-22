"""练习 3（配第 3 步）：给校验器加一条"一天别排太满"

目标：体会"能用代码判断的，就别让模型自评"。
要求：
  - 一天的景点时长（guide 里每个景点的 hours）加起来超过 max_hours，就报一个问题
  - 问题格式和 trip_planner/checks.py 一样：{"days": [第几天], "text": "说清楚一共几小时"}
  - 攻略里没有的景点跳过
验收：python exercises/ex3_day_load.py
接进真的图：在 trip_planner/checks.py 的 check_itinerary() 返回之前，把这里的结果加进 problems，
再运行 step3，就能看到模型排得太满时被拦下来自动重排。
"""

from __future__ import annotations

from trip_planner.render import spot_index


def check_day_load(itinerary: list[dict], guide: dict, max_hours: float = 8) -> list[dict]:
    spots = spot_index(guide)  # {"tyo-meiji": {"name": "明治神宫", "hours": 1.5, ...}, ...}
    raise NotImplementedError  # TODO


if __name__ == "__main__":
    import checks

    checks.run(checks.check_day_load, check_day_load)
