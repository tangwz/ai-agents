# 第一节课：Agent 基础（45 分钟）

## 一条主线

几段代码用的是**同一套工具**（`trip_planner/mock_api.py` + `trip_planner/tools.py`），解决的是同一件事：帮用户安排一次出行。每一段只比上一段多解决一个问题：

| 时间 | 段落 | 文件 | 这一段解决的问题 | 留给下一段的问题 |
|---|---|---|---|---|
| 0–10′ | 1. 手写 ReAct | `steps/step1_react_loop.py` | agent 到底是什么：一个"还要调工具就继续"的循环 | 说一句"直接订"它就真订了，没人拦 |
| 10–16′ | 2. LangGraph 基础 | `steps/step2_langgraph_basics.py` | 把循环画成图；checkpointer 让对话能续上 | 图有了，在哪里插一个"停下来问人"？ |
| 16–20′ | 2.5 下单前确认 | `steps/step2_5_confirm_booking.py` | 加一个节点 + `interrupt`，下单前停下 | 只会拦下单；行程排到一半情况变了怎么办？ |
| 20–45′ | 3. Trip Planner | `steps/step3_trip_planner.py` + `trip_planner/` | 固定流程、代码校验、局部重排、断点续跑 | 第二节课：挂进个人 agent，加记忆和后台任务 |

## 时间切分（建议）

时间是估的，上课前请用真模型完整排练一遍并计时；真模型每次调用要等几秒，第 3 步一轮下来要调 6~8 次。

**0–10′ 手写 ReAct** → 讲稿 [01-react-loop.md](01-react-loop.md)
- 3′ 讲清 `react_loop()` 的三段：Reason / Act / Observe
- 3′ 现场跑一次默认问题，对着终端指出每一步
- 2′ 换成"去巴黎"：工具报错，看模型怎么应对
- 2′ 说"直接帮我订最便宜的那班"：**让大家亲眼看到它没问就下单了**

**10–16′ LangGraph 基础** → 讲稿 [02-langgraph-basics.md](02-langgraph-basics.md)
- 3′ 左右分屏对照第 1 步：同一段逻辑换成图
- 3′ 跑两轮对话，第二轮只说"换成五星"，讲 checkpointer 和 thread_id

**16–20′ 下单前确认** → 讲稿 [02b-confirm-booking.md](02b-confirm-booking.md)
- 2′ 看代码：条件边多一个去处，加一个 `confirm` 节点
- 2′ 跑同一句"直接帮我订"，这次停下来了；拒绝一次、同意一次

**20–45′ Trip Planner** → 讲稿 [03-trip-planner.md](03-trip-planner.md)。14 个节点**只精讲三处**：
- 4′ 架构图：为什么流程固定，只在要判断的地方用模型
- 3′ 精讲一：下单前确认（2.5 步刚讲过，这里只点"恢复时节点从头重跑"的坑）
- 6′ 精讲二：校验 + 自动修复（行程排在落地前被拦下来）
- 8′ 精讲三："第二天下雨了"：反问 → 只重排第 2 天 → 中途 Ctrl+C 再续跑
- 4′ 换真接口、第二节课预告、布置练习

解析需求、挑方案、渲染文字这些节点不讲，留作课后阅读。

## 练习

默认**课后做**；每个约 3~5 分钟，离线自动验收，不需要 API Key。如果课时能加长，在对应步骤后面现场做。

| 练习 | 配哪一步 | 做什么 | 验收 |
|---|---|---|---|
| 1 | 第 1 步 | 加一个查天气的工具 | `python exercises/ex1_weather_tool.py` |
| 2 | 第 2 步 | 改条件边，让下单先去确认（就是 2.5 步的前一半） | `python exercises/ex2_route.py` |
| 3 | 第 3 步 | 给校验器加一条"一天别排太满" | `python exercises/ex3_day_load.py` |

参考答案在 `exercises/solutions/`。

## 课前检查清单

- [ ] Python ≥ 3.10，`pip install -e ".[dev]"` 装好，`pytest -q` 全绿（不需要 Key）
- [ ] 对照官网确认 `.env` 里的模型名还在用（模型会下线、改名）
- [ ] 用上课要用的模型把下面几条**都真跑一遍**，并计时：
  - [ ] `python steps/step1_react_loop.py`，以及"去巴黎""直接帮我订"两句
  - [ ] `python steps/step2_langgraph_basics.py`
  - [ ] `python steps/step2_5_confirm_booking.py`
  - [ ] `python steps/step3_trip_planner.py --demo-rain`
- [ ] 特别看一眼：真模型听到"直接帮我订"会不会自己先反问（会的话就换 `--offline` 演示这一段），听到"第二天下雨了"会不会反问
- [ ] 备用方案：现场断网或模型出问题时，每个脚本都可以加 `--offline`，回答是预设的，工具、图、暂停、续跑都是真的在跑
- [ ] 准备好 mermaid.live 页面，或者提前把 `--mermaid` 的输出渲染成图

## 和 Maven「AIML System Design」第 3 周的关系

如果学员上过 Maven「AIML System Design」第 3 周多 Agent 单元的 Trip Planner，可以这样衔接：多 Agent 的重点是**把一个大任务拆给多个专职角色**；这节往下挖另外两件事：

1. **规划怎么收敛**：产出不对怎么办？→ 用代码写的校验器检查、限次数自动修、约束只有用户能改、只重排允许改的那几天。
2. **执行到一半被打断怎么办**：用户说"第二天下雨了"→ 图暂停（interrupt）、状态存档（checkpoint）、问清楚再改，已经订好的机票酒店不动。

**说清楚一点：这节的 Trip Planner 不是多 Agent。** `research_flights / research_hotels / research_guide` 是三个并行的普通函数，里面没有模型。它和多 Agent 相同的只有"分头干活再汇总"的图结构；要变成多 Agent，就把其中某个节点换成一个自己会调工具的 agent，图的连法不用变。

上课前请对照 Maven 那节的实际内容核对一下这段说法。
