# 第 3 步：用 LangGraph 实现 Trip Planner（约 25 分钟）

入口：`steps/step3_trip_planner.py`（命令行，负责和人交互）
实现：`trip_planner/` 包（第二节课直接 import）

| 文件 | 内容 |
|---|---|
| `trip_planner/state.py` | 结构化输出的 Pydantic 模型 + 图的状态 `TripState` |
| `trip_planner/prompts.py` | 所有 LLM 节点的提示词 |
| `trip_planner/nodes.py` | 14 个节点 + 确定性校验器 `check_itinerary()` + 收敛参数 |
| `trip_planner/graph.py` | 把节点连成图，`build_trip_planner()` |
| `trip_planner/render.py` | 把状态渲染成给人看的文字 |
| `trip_planner/mock_api.py` | 假接口（和前两步共用） |

## 1. 为什么不用一个大 ReAct 循环（2 分钟）

第 1、2 步的 agent 让模型自己决定所有事。订机票酒店这种任务这样做有三个问题：
- **下单不可控**：模型想调 `book_flight` 就调了，没有人确认；
- **流程不可控**：先查还是先订、排完行程要不要给人看，全靠 prompt 约束；
- **改不动**：用户说"第二天下雨了"，模型很容易把整个行程推翻重来，甚至重新订票。

所以第 3 步换个思路：**流程用图写死，只在需要判断的地方用模型**。

## 2. 架构

```mermaid
flowchart TD
    S([开始]) --> P[parse_request<br/>LLM 解析需求]
    P --> F[research_flights]
    P --> H[research_hotels]
    P --> G[research_guide]
    F & H & G --> SEL[select_options<br/>LLM 挑方案]
    SEL --> C{{confirm_booking ⏸<br/>人确认下单}}
    C -- 换方案 --> SEL
    C -- 确认 --> B[book<br/>下单]
    B --> D[draft_itinerary<br/>LLM 排行程]
    D --> V[verify_itinerary<br/>代码校验]
    V -- 有问题且没超上限 --> R[revise_itinerary<br/>LLM 局部重排]
    R --> V
    V -- 通过/超上限 --> RV{{review ⏸<br/>人审阅}}
    RV -- 确认 --> FIN[finalize]
    RV -- 提意见 --> I[interpret_feedback<br/>LLM 理解反馈]
    I -- 信息不够 --> A{{ask_user ⏸<br/>反问}}
    A --> I
    I -- 改 --> R
    I -- 满意 --> FIN
    FIN --> E([结束])
```

（`python steps/step3_trip_planner.py --mermaid` 打印的是 LangGraph 自动生成的版本。）

节点分三类，讲的时候可以按颜色标：
- **LLM 节点**（要判断）：解析需求、挑方案、排行程、理解反馈、局部重排。全部用**结构化输出**（`state.py` 里的 Pydantic 模型）。
- **确定性节点**（不用判断）：调研、下单、校验、收尾。参数已经确定，直接调 `mock_api`，不再让模型"决定"一次。
- **人工节点**（⏸）：下单前确认、审阅行程、反问。用 `interrupt()`。

## 3. 状态设计（`state.py`）

几条原则，值得花一分钟讲：
- **状态里只放 dict / list / str**。Pydantic 只用来约束模型输出，存进状态前 `.model_dump()`。这样存到 SQLite、换进程恢复都没有序列化问题。
- **日期由代码算**（`trip_dates()`），模型只负责"排什么"。模型算日期容易错。
- **`log` 字段带 `operator.add`**：三个调研节点并行写同一个字段，需要合并规则，否则会冲突。
- **`request` 可以直接传进来**：传了就跳过 LLM 解析。第二节课的个人 agent 会从记忆里组装好需求直接传。

## 4. 并行调研：扇出与汇合

```python
for r in ["research_flights", "research_hotels", "research_guide"]:
    g.add_edge("parse_request", r)                       # 扇出：三个节点并行
g.add_edge(["research_flights", "research_hotels", "research_guide"], "select_options")  # 汇合：都完成才往下
```

这里就是"多 Agent"最朴素的形态：三个专职角色并行干活，结果汇总给一个决策者。真接口下它们可以各自是一个 ReAct 子 agent，结构不变。

## 5. 人工介入：interrupt（核心）

`confirm_booking` 节点：

```python
answer = interrupt({"type": "confirm_booking", "text": "准备下单……确认吗？"})
if answer.get("approved"): ...
```

执行到 `interrupt()`，整张图暂停，状态写进 checkpoint，`invoke`/`stream` 返回。调用方（CLI 或第二节课的个人 agent）拿到 payload 给人看，收到回答后：

```python
app.invoke(Command(resume={"approved": True}), config)   # 同一个 thread_id
```

**必须讲的坑**：恢复时，这个节点**从第一行重新执行**，只是这次 `interrupt()` 直接返回人的回答。所以：
- `interrupt()` 之前不能有副作用——下单放在后面单独的 `book` 节点；
- `mock_api` 的预订号由参数确定性生成（幂等），万一重跑也不会重复下单。真接口也要这样做（传幂等键）。

interrupt 的 payload 只放"要给人看的文字 + 类型"，resume 的值是结构化的 `{"approved": ..., "feedback": ...}`。这样 CLI、网页、第二节课的聊天界面都能复用同一张图。

## 6. 规划与收敛（核心）

"收敛"指的是：每一轮改动都让行程更接近"可以交付"，不会越改越乱、也不会无限循环。代码里有五个手段：

| 手段 | 在哪 | 防的是什么 |
|---|---|---|
| **确定性校验器** | `check_itinerary()` | 不让模型自己判断"我改好了没"。用代码查：天数对不对、景点是不是编的、有没有重复、雨天有没有排户外 |
| **自动修复有上限** | `MAX_AUTO_REPAIRS = 2`，`_after_verify()` | 校验不过就自动改，但最多 2 次；还不行就带着问题交给人，而不是一直循环 |
| **约束只增不减** | `interpret_feedback` 里合并 `constraints` | "第 2 天下雨 → 只排室内"一旦加上，之后每一版都要满足，后面的修改不会把它改回去 |
| **局部重排** | `revise_itinerary` 只替换返回的那几天 | 只动受影响的天，其它天和已经下的单原样保留。用户已经认可的部分不会被推翻 |
| **追问有上限** | `MAX_QUESTIONS = 2` | 问两次还不清楚就按最合理的理解去改，不没完没了地问 |

再加上 `MAX_SELECTION_ROUNDS = 3`（换机票酒店方案的轮数）。

## 7. 现场演示："第二天下雨了"（7 分钟）

```bash
python steps/step3_trip_planner.py --demo-rain
```

`--demo-rain` 会自动输入（方便讲的时候不用打字）：确认下单 → 审阅时说"第二天下雨了" → agent 反问时回答"第二天全换成室内的吧，其他天别动" → 确认。

讲解顺序：
1. **并行调研**：三行 `[research_*]` 日志顺序不固定——它们是并行的。
2. **第一个 ⏸**：下单前停下来。此时还没调过任何 `book_*`。
3. **校验通过 → 第二个 ⏸**：给人看第 1 版行程。
4. **"第二天下雨了"**：`interpret_feedback` 判断信息不够（全换室内？还是和第 3 天对调？），**反问**——第三个 ⏸。同时加了硬约束 `第 2 天 indoor_only`。
5. **回答后局部重排**：只改第 2 天。如果模型改得不彻底（比如留了个户外景点），`verify_itinerary` 会拦住，自动再修一次——这就是收敛循环。
6. **最终总结**：订单号和第 1 版时完全一样（没有重新下单），修改记录列出每一版改了什么。

**再演示断点续跑**（强烈建议）：

```bash
python steps/step3_trip_planner.py --thread rain-demo
# 在审阅行程的 ⏸ 处按 Ctrl+C 退出
python steps/step3_trip_planner.py --thread rain-demo
# "发现这个行程停在等你回答的地方，从断点继续"，前面的调研、下单都不会重跑
python steps/step3_trip_planner.py --thread rain-demo --history
# 看这个 thread 存下来的每一个 checkpoint
```

状态存在 `.checkpoints/trips.sqlite`。

## 8. 换成真接口（一句话 + 指一下代码）

> 只改 `trip_planner/mock_api.py`：保持 5 个函数的名字、参数和返回结构不变，把里面读 JSON 换成调真 API（机票/酒店的分销接口、地图或点评类的 POI 接口），Key 放环境变量。工具层、图、节点一行都不用改。

落地时要多注意三件事：
- 下单接口一定要传**幂等键**（比如用 thread_id + 航班号），配合 interrupt 的"节点重跑"语义；
- 真接口会慢、会失败：调研节点里加超时和重试，失败时返回 `{"error": ...}` 而不是抛异常（`select_options` 已经会处理"没得选"的情况）；
- 价格会变：确认和下单之间价格可能已经变了，`book` 节点里要比对价格，变了就再 interrupt 一次让人确认。

## 9. 第二节课会怎么用它（1 分钟预告）

第二节课做个人 agent，这节的代码原样复用：
- **当技能挂进去**：`from trip_planner import build_trip_planner`，个人 agent 遇到"订旅行"就调用这张图（或者作为子图挂进去），interrupt 的 `text` 直接展示在聊天里。
- **记忆**：记住"靠窗、四星以上"后，通过 `known_preferences`（或直接组装 `request`）传进来——`state.py` 里已经留好了字段，`book_flight` 的 `seat_preference`、`search_hotels` 的 `min_stars` 已经接通。
- **后台任务盯降价**：直接调 `mock_api.search_flights()` 轮询价格；发现降价时可以用 `graph.update_state()` 往暂停中的行程里写一条消息。
- **模型**：`llm_provider` 和同一套环境变量，不用改。

## 常见问题

- **这还算 agent 吗？流程都写死了。** 算，这是"规划 + 执行"型 agent：流程骨架固定，每个节点里的判断交给模型。真实产品里大部分 agent 是这种形态，完全自由的 ReAct 只适合低风险、短流程的任务。
- **模型不支持结构化输出怎么办？** `llm_provider.structured()` 对 OpenAI 格式统一走 function calling，DeepSeek 等兼容服务一般都支持。如果某个模型连 function calling 都不支持，这个课程的代码都跑不了，换模型。
- **为什么 review 之后不直接让模型改，要先 interpret_feedback？** 拆开之后，"要不要问""要加什么约束""改哪几天"都变成结构化字段，路由和校验能用代码做。混在一起就又回到了"全靠模型自觉"。
