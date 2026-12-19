"""第 3 步：用 LangGraph 做 Trip Planner（约 25 分钟）

和前两步用的是同一套工具（trip_planner/mock_api.py），但不再让模型自由循环，而是：
  - 显式规划：解析需求 → 并行调研 → 选方案 → 下单 → 排行程 → 校验 → 人审阅
  - 人工介入（interrupt）：下单前确认；行程不满意时可以提变化；信息不够时 agent 反问
  - 状态保存（checkpoint）：存到 SQLite，Ctrl+C 退出后用同一个 --thread 接着跑
  - 收敛：确定性校验 + 自动修复上限 + 约束只增不减 + 局部重排 + 追问上限

运行：
    python steps/step3_trip_planner.py                       # 交互式，用默认需求
    python steps/step3_trip_planner.py "我叫小王，下周五从北京去成都玩 3 天"
    python steps/step3_trip_planner.py --demo-rain           # 课堂演示：审阅时说"第二天下雨了"，全自动输入
    python steps/step3_trip_planner.py --thread trip-xxx     # 接着跑之前中断的行程
    python steps/step3_trip_planner.py --thread trip-xxx --history   # 看这个行程存了哪些 checkpoint
    python steps/step3_trip_planner.py --mermaid             # 打印图结构
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from trip_planner import build_trip_planner

CHECKPOINT_DB = Path(__file__).resolve().parent.parent / ".checkpoints" / "trips.sqlite"

DEFAULT_REQUEST = "我叫小李，2027-01-15 从上海去东京玩 3 天，飞机要靠窗，酒店四星以上，喜欢历史和美食。"

# --demo-rain 的自动输入：按 interrupt 类型依次取
DEMO_RAIN_ANSWERS = {
    "confirm_booking": ["y"],
    "review_itinerary": ["第二天下雨了", "y"],
    "question": ["第二天全换成室内的吧，其他天别动"],
}

YES = {"y", "yes", "ok", "好", "好的", "可以", "确认", "行", "没问题"}


def ask_human(payload: dict, scripted: dict | None) -> dict:
    """把 interrupt 的 payload 给人看，收集回答，转成节点期望的 resume 值。"""
    kind = payload["type"]
    print("\n" + "─" * 60 + f"\n⏸  {payload['text']}")
    if kind == "confirm_booking":
        print("（y 确认；直接说想怎么换，比如\"换便宜点的酒店\"；n 取消）")
    if scripted is not None:
        queue = scripted.get(kind) or ["y"]
        answer = queue.pop(0)
        print(f"> {answer}    ← 演示脚本自动输入")
        time.sleep(0.5)
    else:
        answer = input("> ").strip()
    print("─" * 60)

    if kind == "question":
        return {"answer": answer}
    if answer.lower() in YES:
        return {"approved": True}
    if kind == "confirm_booking" and answer.lower() in {"n", "no", "取消"}:
        return {"approved": False, "feedback": ""}
    return {"approved": False, "feedback": answer}


def run(app, config: dict, first_input, scripted: dict | None) -> None:
    inp = first_input
    while True:
        # stream 跑到下一个 interrupt 或者结束为止
        for update in app.stream(inp, config, stream_mode="updates"):
            for node, output in update.items():
                if node == "__interrupt__":
                    continue
                for line in (output or {}).get("log", []):
                    print(f"  [{node}] {line}")

        snapshot = app.get_state(config)
        if not snapshot.interrupts:  # 没有待回答的问题 = 跑完了
            break
        answer = ask_human(snapshot.interrupts[0].value, scripted)
        inp = Command(resume=answer)  # 带着人的回答，从暂停的节点继续

    values = snapshot.values
    print("\n" + (values.get("summary") or f"结束，状态：{values.get('status')}"))


def main() -> None:
    parser = argparse.ArgumentParser(description="Trip Planner（第一节课第 3 步）")
    parser.add_argument("request", nargs="?", default=DEFAULT_REQUEST, help="旅行需求（自然语言）")
    parser.add_argument("--thread", help="行程 ID；同一个 ID 可以断点续跑。不传就新建一个")
    parser.add_argument("--demo-rain", action="store_true", help="自动演示：中途说第二天下雨")
    parser.add_argument("--history", action="store_true", help="列出这个 thread 的 checkpoint")
    parser.add_argument("--mermaid", action="store_true", help="打印图结构（mermaid）")
    args = parser.parse_args()

    if args.mermaid:
        print(build_trip_planner(llm=object()).get_graph().draw_mermaid())
        return

    CHECKPOINT_DB.parent.mkdir(exist_ok=True)
    # check_same_thread=False：三个调研节点并行跑在不同线程里，都要写 checkpoint
    saver = SqliteSaver(sqlite3.connect(CHECKPOINT_DB, check_same_thread=False))
    app = build_trip_planner(checkpointer=saver)

    thread = args.thread or f"trip-{time.strftime('%m%d-%H%M%S')}"
    config = {"configurable": {"thread_id": thread}}
    snapshot = app.get_state(config)

    if args.history:
        for i, s in enumerate(app.get_state_history(config)):  # 最新的在前
            print(f"{i:>3}  step={s.metadata.get('step'):>3}  下一步={list(s.next) or '结束'}")
        return

    print(f"行程 ID：{thread}   （随时 Ctrl+C，之后用 --thread {thread} 接着跑）\n")
    scripted = {k: list(v) for k, v in DEMO_RAIN_ANSWERS.items()} if args.demo_rain else None

    if snapshot.interrupts:
        print("发现这个行程停在等你回答的地方，从断点继续。")
        first = Command(resume=ask_human(snapshot.interrupts[0].value, scripted))
    elif snapshot.next:
        print("发现这个行程上次没跑完，从断点继续。")
        first = None  # 传 None = 从最后一个 checkpoint 接着跑
    elif snapshot.values:
        print("这个行程已经结束了：\n\n" + (snapshot.values.get("summary") or snapshot.values.get("status", "")))
        return
    else:
        print(f"需求：{args.request}\n")
        first = {"user_input": args.request}

    try:
        run(app, config, first, scripted)
    except (KeyboardInterrupt, EOFError):
        print(f"\n\n已暂停。状态都在 checkpoint 里，运行这个命令继续：\n"
              f"  python steps/step3_trip_planner.py --thread {thread}")
        sys.exit(130)


if __name__ == "__main__":
    main()
