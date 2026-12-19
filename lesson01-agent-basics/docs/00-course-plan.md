# 第一节课：Agent 基础（45 分钟）

## 一条主线

三段代码用的是**同一套工具**（`trip_planner/mock_api.py` + `trip_planner/tools.py`），解决的是同一件事：帮用户安排一次出行。每一段只比上一段多解决一个问题：

| 时间 | 段落 | 文件 | 这一段解决的问题 | 留给下一段的问题 |
|---|---|---|---|---|
| 0–10′ | 手写 ReAct 循环 | `steps/step1_react_loop.py` | agent 到底是什么：一个 `while 还要调工具` 的循环 | 流程全在模型脑子里，看不见、存不住、不能暂停 |
| 10–20′ | LangGraph 基础 | `steps/step2_langgraph_basics.py` | 把循环画成图：State / Node / Edge / 条件边；checkpointer 让对话能续上 | 模型想订就订，没人拦；行程排到一半出变化怎么办 |
| 20–45′ | Trip Planner | `steps/step3_trip_planner.py` + `trip_planner/` | 显式规划、人工介入（interrupt）、断点续跑（checkpoint）、规划收敛 | 第二节课：挂进个人 agent，加记忆和后台任务 |

## 时间切分（建议）

**0–10′ 手写 ReAct** → 讲稿 [01-react-loop.md](01-react-loop.md)
- 2′ 打开文件，讲清 `react_loop()` 的三段：Reason / Act / Observe
- 4′ 现场跑一次，对着终端输出指出每一步
- 2′ 改个参数故意让工具报错（比如日期写成 `15/01/2027`），看模型怎么自己改
- 2′ 抛问题：如果它直接调了 `book_flight` 呢？过渡到 LangGraph

**10–20′ LangGraph 基础** → 讲稿 [02-langgraph-basics.md](02-langgraph-basics.md)
- 3′ 左右分屏对照第 1 步：同一段逻辑换成图
- 2′ `--mermaid` 打印图，贴到 mermaid.live
- 3′ 跑两轮对话，第二轮只说"换成五星"——讲 checkpointer 和 thread_id
- 2′ 小结：图 = 可见的控制流；checkpoint = 每一步的存档。第 3 步两样都要用到

**20–45′ Trip Planner** → 讲稿 [03-trip-planner.md](03-trip-planner.md)
- 4′ 架构图 + 状态设计：为什么不用一个大 ReAct 循环
- 5′ 并行调研 + 选方案 + 下单前确认（第一个 interrupt）
- 5′ 排行程 + 确定性校验 + 自动修复（收敛循环）
- 7′ 现场演示"第二天下雨了"：追问 → 局部重排 → 再审阅；中途 Ctrl+C 再续跑
- 2′ 换真接口怎么做（一句话 + 指给大家看 `mock_api.py`）
- 2′ 预告第二节课：这些代码怎么被个人 agent 复用

## 课前检查清单

- [ ] Python ≥ 3.10，`pip install -e ".[dev]"` 装好
- [ ] `.env` 填好，并且 `python steps/step1_react_loop.py` 真跑通过一次（确认模型和 Key 可用）
- [ ] `pytest -q` 全绿（不需要 Key）
- [ ] 提前跑一次 `python steps/step3_trip_planner.py --demo-rain`，确认所用模型的结构化输出没问题
- [ ] 准备好 mermaid.live 页面，或者提前把 `--mermaid` 的输出渲染成图放进幻灯片
- [ ] 现场模型出问题时的备用方案：把提前跑好的 `--demo-rain` 终端输出截图放进幻灯片；`pytest -q -k rain` 可以证明流程本身没问题（用假模型，不联网）

## 和 Maven「AIML System Design」第 3 周的关系

如果学员上过 Maven「AIML System Design」第 3 周多 Agent 单元的 Trip Planner，可以这样衔接：多 Agent 的重点是**把一个大任务拆给多个专职角色**；这节在它的基础上再往下挖两件事：

1. **规划怎么收敛**：多个角色产出拼起来不对怎么办？→ 用代码写的校验器检查、限次数自动修、约束只增不减、只重排受影响的那几天。
2. **执行到一半被打断怎么办**：用户说"第二天下雨了"→ 图暂停（interrupt）、状态存档（checkpoint）、问清楚再改，已经订好的机票酒店一个字不动。

本节里的"多角色"对应 `research_flights / research_hotels / research_guide` 三个并行节点。上课前请对照 Maven 那节的实际内容核对一下这段说法。
