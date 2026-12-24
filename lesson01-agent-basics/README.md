# 第一节课：Agent 基础 —— 从手写 ReAct 到 Trip Planner

45 分钟，一条线：**手写 ReAct 循环 → LangGraph 基础 → 下单前人工确认 → 用 LangGraph 做 Trip Planner**。
几段代码用同一套工具（查/订机票、查/订酒店、查攻略，全部是假数据），一段比一段完整。
第 3 步的重点是**规划与收敛**：行程排到一半用户说"第二天下雨了"，agent 停下来问清楚，只重排允许改的那天，已经订的票不动；靠的是 LangGraph 的 checkpoint 和 interrupt，以及用代码写的校验。

没有 API Key 也能先跑起来：装好后每个脚本加 `--offline` 即可。

## 目录

```
lesson01-agent-basics/
├── README.md                     ← 本文件
├── .env.example                  ← 模型配置模板（复制成 .env）
├── pyproject.toml
├── docs/                         ← 过程说明 / 讲稿素材
│   ├── 00-course-plan.md         ← 45 分钟时间线、课前检查清单、和 Maven 课的衔接
│   ├── 01-react-loop.md          ← 第 1 步讲稿
│   ├── 02-langgraph-basics.md    ← 第 2 步讲稿
│   ├── 02b-confirm-booking.md    ← 第 2.5 步讲稿
│   └── 03-trip-planner.md        ← 第 3 步讲稿（架构、interrupt、收敛、演示脚本、换真接口、第二节课衔接）
├── steps/                        ← 课堂代码（可以直接运行的脚本）
│   ├── step1_react_loop.py       ← 第 1 步：手写 ReAct 循环（~10′）
│   ├── step2_langgraph_basics.py ← 第 2 步：同一个 agent 用 LangGraph 写（~6′）
│   ├── step2_5_confirm_booking.py ← 第 2.5 步：下单前停下来问人（~4′）
│   ├── step3_trip_planner.py     ← 第 3 步：Trip Planner 命令行入口（~25′）
│   └── demo.py                   ← 默认日期 + --offline 的假模型（不用讲）
├── exercises/                    ← 3 个练习，离线自动验收；参考答案在 solutions/
├── llm_provider/                 ← 可复用：模型接入（环境变量切换 OpenAI / Anthropic / DeepSeek…）
│   └── __init__.py
├── trip_planner/                 ← 可复用：工具 + 假数据 + Trip Planner 图（第二节课直接 import）
│   ├── mock_api.py               ← 假接口层（换真接口只改这里）
│   ├── tools.py                  ← 给模型用的 5 个工具，几段代码共用
│   ├── state.py                  ← 结构化输出模型 + 图的状态
│   ├── prompts.py                ← 提示词
│   ├── nodes.py                  ← 节点 + 收敛参数
│   ├── checks.py                 ← 行程校验器（用代码检查，不靠模型自评）
│   ├── graph.py                  ← 连图：build_trip_planner()
│   ├── render.py                 ← 状态 → 给人看的文字
│   └── data/                     ← 假数据：flights.json / hotels.json / guides.json
└── tests/                        ← 离线测试（假模型，不需要 API Key）
```

## 每一步对应的文件

| 步骤 | 运行的脚本 | 用到的模块 | 讲稿 |
|---|---|---|---|
| 1. 手写 ReAct（~10′） | `steps/step1_react_loop.py` | `llm_provider`、`trip_planner/tools.py`、`mock_api.py` | `docs/01-react-loop.md` |
| 2. LangGraph 基础（~6′） | `steps/step2_langgraph_basics.py` | 同上 + LangGraph `StateGraph` / `ToolNode` / `InMemorySaver` | `docs/02-langgraph-basics.md` |
| 2.5 下单前确认（~4′） | `steps/step2_5_confirm_booking.py` | 同上 + `interrupt` / `Command` | `docs/02b-confirm-booking.md` |
| 3. Trip Planner（~25′） | `steps/step3_trip_planner.py` | `trip_planner/` 全部 + `SqliteSaver` + `interrupt` | `docs/03-trip-planner.md` |

## 跑起来

需要 Python **3.10+**（LangGraph 的要求）。

```bash
cd lesson01-agent-basics
```

```bash
python3 -m venv .venv && source .venv/bin/activate
```

```bash
pip install -e ".[dev]"
```

`-e` 是可编辑安装：`steps/` 里的脚本和第二节课的代码都能直接 `import llm_provider` / `import trip_planner`。

### 配置模型

```bash
cp .env.example .env
```

然后编辑 `.env`，只有这几个变量（模型会下线、改名，下面的名字核对于 2026-12-22，用之前对照官网确认）：

| 变量 | 必填 | 说明 |
|---|---|---|
| `LLM_PROVIDER` | 是 | `openai` 或 `anthropic`。DeepSeek、通义、Kimi、vLLM、Ollama 等**兼容 OpenAI 格式**的都填 `openai` |
| `LLM_MODEL` | 是 | 模型名，如 `gpt-6-luna`、`claude-sonnet-5-6`、`deepseek-flash` |
| `LLM_API_KEY` | 是 | API Key |
| `LLM_BASE_URL` | 否 | 自定义接口地址。DeepSeek 填 `https://api.deepseek.com`；留空用官方地址，不受系统里 `OPENAI_BASE_URL` / `ANTHROPIC_BASE_URL` 影响 |
| `LLM_REASONING_EFFORT` | DeepSeek 必填 | 思考强度，仅 `openai` 格式。DeepSeek 填 `none`：它默认开思考，思考时不接受强制调用工具，第 3 步会报 400。其它留空 |
| `LLM_TEMPERATURE` | 否 | 留空用模型默认值（不少新模型不接受这个参数） |

示例：

```ini
# DeepSeek（不用改代码，只改环境变量）
LLM_PROVIDER=openai
LLM_MODEL=deepseek-flash
LLM_API_KEY=sk-...
LLM_BASE_URL=https://api.deepseek.com
LLM_REASONING_EFFORT=none
```

```ini
# Claude
LLM_PROVIDER=anthropic
LLM_MODEL=claude-sonnet-5-6
LLM_API_KEY=sk-ant-...
```

也可以不用 `.env`，直接 `export` 这些环境变量。

### 运行

下面每条命令都可以加 `--offline`：不需要 API Key，模型的回答是预设的，工具和流程是真的在跑。

```bash
python steps/step1_react_loop.py
```

```bash
python steps/step2_langgraph_basics.py
```

```bash
python steps/step2_5_confirm_booking.py
```

```bash
python steps/step3_trip_planner.py --demo-rain
```

第 3 步的其它用法：

```bash
python steps/step3_trip_planner.py                                   # 交互式，自己输入回答
python steps/step3_trip_planner.py "我叫小王，下周五从北京去成都玩 3 天，五星酒店"
python steps/step3_trip_planner.py --price-change 20                 # 演示：你确认之后涨价 20%，图会停下来再问一次
python steps/step3_trip_planner.py --sold-out                        # 演示：你确认之后航班订完了，回到调研重选
python steps/step3_trip_planner.py --thread my-trip                  # 指定行程 ID；Ctrl+C 后用同一个 ID 续跑
python steps/step3_trip_planner.py --thread my-trip --history        # 看这个行程的 checkpoint 历史
python steps/step3_trip_planner.py --mermaid                         # 打印图结构（贴到 mermaid.live）
```

假数据覆盖的航线：上海⇄东京、北京⇄东京、上海⇄大阪、上海⇄成都、北京⇄成都；酒店和攻略覆盖东京、大阪、成都。日期随便填（每天都有航班，价格按日期浮动）。其它城市会返回"假数据里没有"，agent 会如实说明。

### 离线测试（不需要 API Key）

```bash
pytest -q
```

用假模型把每一步都跑一遍，包括完整的"下雨 → 反问 → 局部重排 → 自动修复 → 确认"流程，并且每次回答前都重建 app 来模拟进程重启后续跑。`tests/test_convergence.py` 专门让假模型犯错（多改了别的天、排在落地前、丢掉约束……），验证代码拦得住；`tests/test_booking.py` 测下单这一段：预算、涨价、售罄、超时重试。

### 练习

```bash
python exercises/ex1_weather_tool.py   # 配第 1 步：加一个查天气的工具
python exercises/ex2_route.py          # 配第 2 步：改条件边
python exercises/ex3_day_load.py       # 配第 3 步：给校验器加一条规则
```

补上文件里的 `TODO` 再运行，会逐条告诉你哪里还不对。

## 换成真接口

只改 `trip_planner/mock_api.py`：保持 `search_flights / book_flight / search_hotels / book_hotel / get_city_guide` 这 5 个函数的签名和返回结构不变，把读 JSON 换成调真 API，Key 放环境变量。工具层和图不用动。注意事项（幂等键、超时重试、下单前价格复核）见 `docs/03-trip-planner.md` 第 8 节。

## 第二节课怎么复用

- `llm_provider`：同一套 `LLM_*` 环境变量，`get_chat_model()` 直接用。
- `trip_planner.build_trip_planner(checkpointer=...)`：作为"订旅行"技能挂进个人 agent；遇到 interrupt 把 `payload["text"]` 给用户看，`Command(resume=...)` 继续。
- 记忆（靠窗、四星以上）：调用时传 `known_preferences={"seat": "window", "min_hotel_stars": 4}`，或者直接传组装好的 `request`（跳过 LLM 解析）。
- 后台盯降价：直接调 `trip_planner.mock_api.search_flights()`。

细节见 `trip_planner/__init__.py` 的文档字符串和 `docs/03-trip-planner.md` 第 9 节。
