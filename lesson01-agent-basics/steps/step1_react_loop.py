"""第 1 步：用 Python 手写一个 ReAct 循环（约 10 分钟）

ReAct = Reason（想）→ Act（调工具）→ Observe（看结果）→ 再想……直到不需要工具。
现在的模型都有原生 tool calling，所以"想"和"决定调什么"由模型一次给出：
    模型回复里带 tool_calls  → 还要干活，执行工具，把结果喂回去
    模型回复里没有 tool_calls → 干完了，content 就是最终答案

整个 agent 就是下面 react_loop() 里的一个 for 循环。第 2 步会用 LangGraph 把它画成一张图，
第 2.5 步在下单前加人工确认，第 3 步再加规划、校验和断点续跑。

运行：
    python steps/step1_react_loop.py
    python steps/step1_react_loop.py "下周五从上海去巴黎玩 3 天"      # 工具报错时，模型怎么应对
    python steps/step1_react_loop.py "我叫小李，下周五从上海去东京，直接帮我订最便宜的那班"   # 没人确认就下单
    加 --offline 不需要 API Key（回答是预设的）
"""

from __future__ import annotations

import json
from datetime import date

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage

from demo import demo_date, parse_argv, pick_model
from llm_provider import content_text
from trip_planner.tools import TOOLS

SYSTEM_PROMPT = f"""你是旅行助手，可以查航班、查酒店、查攻略，也能下单。
今天是 {date.today().isoformat()}。
需要数据时就调工具，不要编造航班号、酒店或价格。
用户没明确说"订"之前，只查询和推荐，不要调用 book_ 开头的工具。
最后用中文给出简洁的建议。"""

DEFAULT_QUESTION = f"我 {demo_date()} 从上海去东京玩 3 天，帮我看看航班和四星以上的酒店，再推荐几个景点。"


def react_loop(question: str, llm, tools=TOOLS, max_steps: int = 8, verbose: bool = True) -> str:
    model = llm.bind_tools(tools)  # 把工具说明（名字、参数 schema、docstring）告诉模型
    tools_by_name = {t.name: t for t in tools}

    messages = [SystemMessage(SYSTEM_PROMPT), HumanMessage(question)]

    for step in range(1, max_steps + 1):
        # ---- Reason：模型看完整对话历史，决定下一步 ----
        ai = model.invoke(messages)
        messages.append(ai)

        # ---- 没有工具调用 = 模型认为可以回答了，循环结束 ----
        if not ai.tool_calls:
            return content_text(ai)

        # ---- Act + Observe：逐个执行模型要的工具，把结果作为 ToolMessage 喂回去 ----
        for call in ai.tool_calls:
            if verbose:
                print(f"[第 {step} 步] 调用 {call['name']}({json.dumps(call['args'], ensure_ascii=False)})")
            tool = tools_by_name.get(call["name"])
            if tool is None:
                result = json.dumps({"error": f"没有叫 {call['name']} 的工具"}, ensure_ascii=False)
            else:
                try:
                    result = tool.invoke(call["args"])
                except Exception as e:  # 参数类型不对等：把错误告诉模型，让它自己修正
                    result = json.dumps({"error": f"{type(e).__name__}: {e}"}, ensure_ascii=False)
            if verbose:
                print(f"         ← {result[:120]}{'…' if len(result) > 120 else ''}")
            # tool_call_id 把"结果"和"哪一次调用"对上，模型一次调多个工具时靠它区分
            messages.append(ToolMessage(content=result, tool_call_id=call["id"]))

    # ---- 收敛保护：模型一直调工具停不下来时，强制结束 ----
    return f"（已达到最大步数 {max_steps}，强制停止。实际项目里这里要报警或转人工。）"


if __name__ == "__main__":
    offline, question = parse_argv()
    question = question or DEFAULT_QUESTION
    model = pick_model(offline)
    print(f"用户：{question}\n")
    answer = react_loop(question, model)
    print(f"\n助手：{answer}")
