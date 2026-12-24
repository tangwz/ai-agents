# 第 3 步：用 LangGraph 实现 Trip Planner（约 25 分钟）

入口：`steps/step3_trip_planner.py`（命令行，负责和人交互）
实现：`trip_planner/` 包（第二节课直接 import）

| 文件 | 内容 |
|---|---|
| `trip_planner/state.py` | 结构化输出的 Pydantic 模型 + 图的状态 `TripState` |
| `trip_planner/prompts.py` | 所有 LLM 节点的提示词 |
| `trip_planner/nodes.py` | 16 个节点 + 收敛参数 |
| `trip_planner/checks.py` | 确定性校验器 `check_itinerary()` + 按航班算每天可用时段 |
| `trip_planner/graph.py` | 把节点连成图，`build_trip_planner()` |
| `trip_planner/render.py` | 把状态渲染成给人看的文字 |
| `trip_planner/mock_api.py` | 假接口（和前两步共用） |

**课上只精讲三处**：下单前确认（第 5 节）、校验和自动修复（第 6 节）、下雨重排（第 7 节）。第 3、4 节和其它节点留作课后阅读。

## 1. 为什么不用一个大 ReAct 循环

第 2.5 步拦住了下单，但流程还是模型说了算：
- **流程不可控**：先查还是先订、排完行程要不要给人看，全靠 prompt 约束；
- **改不动**：用户说"第二天下雨了"，模型很容易把整个行程推翻重来，甚至重新订票；
- **对不对没人查**：12:25 才落地，上午却排了景点，模型自己不一定发现。

所以第 3 步换个思路：**流程用图写死，只在需要判断的地方用模型，结果用代码检查**。

## 2. 架构

```mermaid
flowchart TD
    S([开始]) --> P[parse_request<br/>LLM 解析需求]
    P --> F[research_flights]
    P --> H[research_hotels]
    P --> G[research_guide]
    F & H & G --> SEL[select_options<br/>LLM 挑方案]
    SEL --> BUD[check_budget<br/>代码算预算]
    BUD -- 超预算，重选一次 --> SEL
    BUD --> C{{confirm_booking ⏸<br/>人确认下单}}
    C -- 换方案 --> SEL
    C -- 确认 --> RE[revalidate<br/>下单前复核]
    RE -- 涨价太多 --> C
    RE -- 订完了 --> F & H & G
    RE -- 没问题 --> B[book<br/>下单]
    B --> D[draft_itinerary<br/>LLM 排行程]
    D --> V[verify_itinerary<br/>代码校验]
    V -- 有问题且没超上限 --> R[revise_itinerary<br/>LLM 局部重排]
    R --> V
    V -- 通过/超上限 --> RV{{review ⏸<br/>人审阅}}
    RV -- 明确确认 --> FIN[finalize]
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
- **确定性节点**（不用判断）：调研、算预算、下单前复核、下单、校验、收尾。参数已经确定，直接调 `mock_api`，不再让模型"决定"一次。
- **人工节点**（⏸）：下单前确认、审阅行程、反问。用 `interrupt()`。

## 3. 状态设计（`state.py`，课后阅读）

几条原则：
- **分清事实和快照**。用户说的日期、靠窗、约束是事实，写进来就不变，只有用户能改。航班、价格是快照，查完就开始过期：排计划可以用旧的，下单前必须重查。
- **状态里只放 dict / list / str**。Pydantic 只用来约束模型输出，存进状态前 `.model_dump()`。这样存到 SQLite、换进程恢复都没有序列化问题。
- **日期由代码算**（`trip_dates()`），模型只负责"排什么"。模型算日期容易错。
- **`log` 字段带 `operator.add`**：三个调研节点并行写同一个字段，需要合并规则，否则会冲突。
- **`request` 可以直接传进来**：传了就跳过 LLM 解析。第二节课的个人 agent 会从记忆里组装好需求直接传。

## 4. 并行调研：扇出与汇合（课后阅读）

```python
for r in ["research_flights", "research_hotels", "research_guide"]:
    g.add_edge("parse_request", r)                       # 扇出：三个节点并行
g.add_edge(["research_flights", "research_hotels", "research_guide"], "select_options")  # 汇合：都完成才往下
```

**这不是多 Agent**：三个节点都是普通函数，里面没有模型。和多 Agent 相同的只有"分头干活再汇总"的结构。参数已经确定的查询用函数就够了，更快也更稳；哪个调研真的需要自己判断查什么（比如翻很多网页写攻略），再把那个节点换成一个会调工具的 agent，图的连法不变。

**查询失败会自动重试**（`RESEARCH_RETRY`）：隔 1 秒、2 秒，一共试 3 次。重试还不行就报错退出，修好后用同一个 `--thread` 续跑。两个坑：
- LangGraph 默认**不重试 `TimeoutError`**，`retry_on` 要自己写，否则最常见的超时反而不会重试；
- 只给只读的查询加。下单超时的时候，你不知道到底有没有订上，自动重试可能订两次。

## 5. 精讲一：下单前确认和复核

和第 2.5 步是同一招，只是位置固定在流程里。`confirm_booking` 节点：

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

**两个细节**：
- 超预算时，`check_budget` 会先让模型自动重选一次；还是超，或者最便宜的组合都不够，就如实告诉用户，由人决定。金额由代码算：提示词里要求了"控制在预算内"，但有没有做到，得算一遍才知道。
- 直接按回车不算同意，CLI 会再问一次；图里也一样，审阅时没有明确 `approved` 又没写意见，就停在原地继续等。"没说话"不能当成"同意"。

### 确认之后，价格变了怎么办

暂停是有代价的：用户可能隔一天才点确认，这时候票价早变了。用户同意的是**当时看到的那个价**，不是"多少钱都行"。所以 `confirm_booking` 会记下 `quoted_total`，`revalidate` 在下单前重查一遍，再对比：

| 重查的结果 | 怎么办 |
|---|---|
| 没变、涨幅 ≤ 5% | 直接下单，不打扰用户 |
| 涨 5%~15% | 照常下单，但要提醒，并写进最终总结 |
| 涨超过 15%，或者因此超出预算 | 停下来，说清楚原价和现价，重新确认 |
| 降价 | 直接下单，告诉用户省了多少 |
| 订完了 | 回到三个调研节点重查，选新方案，再找用户确认 |

5% 和 15% 是 `nodes.py` 里的两个常量，按业务改。

**现场演示**：

```bash
python steps/step3_trip_planner.py --demo-rain --price-change 20   # 确认之后涨价 20%，图会再问一次
python steps/step3_trip_planner.py --price-change 10               # 只提醒，不停下来
python steps/step3_trip_planner.py --price-change -10              # 降价
python steps/step3_trip_planner.py --sold-out                      # 去程订完了，回到调研
```

都可以加 `--offline`。可以问大家：**如果每涨一块钱都停下来问，会怎样？** 用户会开始不看就点确认，真正该看的那次也就漏掉了。

## 6. 精讲二：校验和自动修复

"收敛"指的是：每一轮改动都让行程更接近"可以交付"，不会越改越乱，也不会无限循环。

关键区分：**提示词是请求，代码才是保证。** 下面每一条，提示词里也都写了，但真正起作用的是代码：

| 手段 | 在哪 | 防的是什么 |
|---|---|---|
| **确定性校验器** | `check_itinerary()` | 不让模型自己判断"我改好了没"。用代码查：天数、编造的景点、重复、雨天排户外、落地前或去机场时还排活动 |
| **自动修复有上限** | `MAX_AUTO_REPAIRS = 2`，`_after_verify()` | 校验不过就自动改，最多 2 次；还不行就带着问题交给人 |
| **只改允许改的天** | `revise_itinerary` 里的 `editable` | 模型多返回的天直接丢掉，用户认可过的部分不会被推翻，已经下的单也不动 |
| **约束只有用户能改** | `interpret_feedback` | "第 2 天只排室内"加上之后，每一版都要满足。模型不能为了通过校验悄悄丢掉它；用户说"放晴了"才能撤销 |
| **追问有上限** | `MAX_QUESTIONS = 2` | 问两次还不清楚就按最合理的理解去改 |

再加上 `MAX_SELECTION_ROUNDS = 3`（换机票酒店方案的轮数）和 `MAX_BUDGET_RETRIES = 1`（超预算自动重选的次数）。

**可用时段怎么算**（`usable_slots()`）：落地后留 2 小时，起飞前留 3 小时，剩下不到 2 小时的时段不排。提示词和校验器用同一个函数，不会出现"告诉模型一套、检查另一套"。

**现场看**：离线演示里，初版故意把浅草寺排在第 1 天上午，而航班 12:25 才落地。终端会显示：

```
[verify_itinerary] 校验：第 1 天上午去不了浅草寺 + 仲见世商店街（去程 NRT 12:25 落地），可用时段：下午、晚上
[revise_itinerary] 第 2 版：浅草寺挪到落地之后的下午
[verify_itinerary] 校验：通过
```

真模型可能一次就排对，那就看不到这一段；想稳定演示就用 `--offline`。

## 7. 精讲三："第二天下雨了"

```bash
python steps/step3_trip_planner.py --demo-rain              # 真模型
python steps/step3_trip_planner.py --demo-rain --offline    # 不需要 API Key，每次输出都一样
```

`--demo-rain` 会自动输入：确认下单 → 审阅时说"第二天下雨了" → 被反问时回答"第二天全换成室内的吧，其他天别动" → 确认。

讲解顺序：
1. **"第二天下雨了"**：`interpret_feedback` 判断信息不够（全换室内，还是放慢节奏？），**反问**，图又停下来。同时加了硬约束：第 2 天只去室内。
2. **回答后局部重排**：日志里写着"只改第 2 天"。离线演示里模型还想顺手改第 3 天，被代码忽略了。
3. **改得不彻底**：第一次留了个户外的上野公园，`verify_itinerary` 拦住，自动再修一次。
4. **最终总结**：订单号和一开始完全一样（没有重新下单），修改记录列出每一版改了什么。

真模型不一定反问，也不一定犯这些错，流程都能走通，只是看到的步骤会少几步。

**再演示断点续跑**（强烈建议）：

```bash
python steps/step3_trip_planner.py --thread rain-demo
# 在审阅行程的 ⏸ 处按 Ctrl+C 退出，再运行同一条命令：
python steps/step3_trip_planner.py --thread rain-demo
# "发现这个行程停在等你回答的地方，从断点继续"，前面的调研、下单都不会重跑
python steps/step3_trip_planner.py --thread rain-demo --history
# 看这个 thread 存下来的每一个 checkpoint
```

有时间的话，续跑之后再说一句"第二天放晴了"：约束被撤销，第 2 天换回户外。断网、超时也一样，出错后用同一个 `--thread` 接着跑就行。状态存在 `.checkpoints/trips.sqlite`。

## 8. 换成真接口（一句话 + 指一下代码）

> 只改 `trip_planner/mock_api.py`：保持 5 个函数的名字、参数和返回结构不变，把里面读 JSON 换成调真 API（机票/酒店的分销接口、地图或点评类的 POI 接口），Key 放环境变量。工具层、图、节点一行都不用改。

落地时要多注意四件事：
- 下单接口一定要传**幂等键**（比如用 thread_id + 航班号），配合 interrupt 的"节点重跑"语义；
- 真接口会慢、会失败：一定要设超时。临时故障（超时、断连）直接抛异常，让 `RESEARCH_RETRY` 去重试，并把你用的 HTTP 库的异常类型加进 `retry_on`；"没有这条航线"这种重试也没用的，返回 `{"error": ...}`；
- 复核和下单之间还有几百毫秒的空档：下单接口如果支持传"预期价格"，就把复核过的价格传过去，让对方在价格不符时拒绝；
- 几张单是分开下的：机票订上了、酒店失败，现在只会列出哪些已经订上。真接口要按业务决定是自动退掉，还是交给人处理。

## 9. 第二节课会怎么用它（1 分钟预告）

第二节课做个人 agent，这节的代码原样复用：
- **当技能挂进去**：`from trip_planner import build_trip_planner`，个人 agent 遇到"订旅行"就调用这张图（或者作为子图挂进去），interrupt 的 `text` 直接展示在聊天里。
- **记忆**：记住"靠窗、四星以上"后，通过 `known_preferences`（或直接组装 `request`）传进来——`state.py` 里已经留好了字段，`book_flight` 的 `seat_preference`、`search_hotels` 的 `min_stars` 已经接通。
- **后台任务盯降价**：直接调 `mock_api.search_flights()` 轮询价格；发现降价时可以用 `graph.update_state()` 往暂停中的行程里写一条消息。
- **模型**：`llm_provider` 和同一套环境变量，不用改。

## 练习 3（课后）

`exercises/ex3_day_load.py`：给校验器加一条"一天别排太满"。写完运行 `python exercises/ex3_day_load.py` 自动验收，再按文件里的说明接进真的图。

## 常见问题

- **这还算 agent 吗？流程都写死了。** 算，这是"规划 + 执行"型 agent：流程骨架固定，节点里的判断交给模型。怎么选看任务：步骤清楚、出错代价高（要花钱、不好撤销）的，流程固定更稳；步骤事先说不清、出错代价低的，用第 1 步那种自由循环更灵活。
- **模型不支持结构化输出怎么办？** `llm_provider.structured()` 对 OpenAI 格式走 function calling，对 Claude 走官方的 structured outputs，原因写在函数注释里。DeepSeek 默认开思考，要设 `LLM_REASONING_EFFORT=none` 才能用。偶尔一次没按格式回答会自动重试一次；完全不支持 function calling 的模型跑不了这套代码，换模型。
- **为什么 review 之后不直接让模型改，要先 interpret_feedback？** 拆开之后，"要不要问""要加什么约束""改哪几天"都变成结构化字段，路由和校验能用代码做。混在一起就又回到了"全靠模型自觉"。
