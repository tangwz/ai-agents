# 第一节课：Agent 基础 —— 从手写 ReAct 到 Trip Planner

45 分钟，三段代码一条线：**手写 ReAct 循环 → LangGraph 基础 → 用 LangGraph 做 Trip Planner**。
三段用同一套工具（查/订机票、查/订酒店、查攻略，全部是假数据），一段比一段完整。
第 3 步的重点是**规划与收敛**：行程排到一半用户说"第二天下雨了"，agent 停下来问清楚，只重排受影响的那天，已经订的票不动；靠的是 LangGraph 的 checkpoint 和 interrupt。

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
│   └── 03-trip-planner.md        ← 第 3 步讲稿（架构、interrupt、收敛、演示脚本、换真接口、第二节课衔接）
├── steps/                        ← 三段课堂代码（可以直接运行的脚本）
│   ├── step1_react_loop.py       ← 第 1 步：手写 ReAct 循环（~10′）
│   ├── step2_langgraph_basics.py ← 第 2 步：同一个 agent 用 LangGraph 写（~10′）
│   └── step3_trip_planner.py     ← 第 3 步：Trip Planner 命令行入口（~25′）
├── llm_provider/                 ← 可复用：模型接入（环境变量切换 OpenAI / Anthropic / DeepSeek…）
│   └── __init__.py
├── trip_planner/                 ← 可复用：工具 + 假数据 + Trip Planner 图（第二节课直接 import）
│   ├── mock_api.py               ← 假接口层（换真接口只改这里）
│   ├── tools.py                  ← 给模型用的 5 个工具，三段代码共用
│   ├── state.py                  ← 结构化输出模型 + 图的状态
│   ├── prompts.py                ← 提示词
│   ├── nodes.py                  ← 节点 + 校验器 + 收敛参数
│   ├── graph.py                  ← 连图：build_trip_planner()
│   ├── render.py                 ← 状态 → 给人看的文字
│   └── data/                     ← 假数据：flights.json / hotels.json / guides.json
└── tests/                        ← 离线测试（假模型，不需要 API Key）
```

## 每一步对应的文件

| 步骤 | 运行的脚本 | 用到的模块 | 讲稿 |
|---|---|---|---|
| 1. 手写 ReAct（~10′） | `steps/step1_react_loop.py` | `llm_provider`、`trip_planner/tools.py`、`mock_api.py` | `docs/01-react-loop.md` |
| 2. LangGraph 基础（~10′） | `steps/step2_langgraph_basics.py` | 同上 + LangGraph `StateGraph` / `ToolNode` / `InMemorySaver` | `docs/02-langgraph-basics.md` |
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

然后编辑 `.env`，只有这几个变量：

| 变量 | 必填 | 说明 |
|---|---|---|
| `LLM_PROVIDER` | 是 | `openai` 或 `anthropic`。DeepSeek、通义、Kimi、vLLM、Ollama 等**兼容 OpenAI 格式**的都填 `openai` |
| `LLM_MODEL` | 是 | 模型名，如 `gpt-4o-mini`、`claude-sonnet-5-5`、`deepseek-chat` |
| `LLM_API_KEY` | 是 | API Key |
| `LLM_BASE_URL` | 否 | 自定义接口地址。DeepSeek 填 `https://api.deepseek.com`；留空用官方地址 |
| `LLM_TEMPERATURE` | 否 | 留空用模型默认值（部分推理模型不接受这个参数） |

示例：

```ini
# DeepSeek（不用改代码，只改环境变量）
LLM_PROVIDER=openai
LLM_MODEL=deepseek-chat
LLM_API_KEY=sk-...
LLM_BASE_URL=https://api.deepseek.com
```

```ini
# Claude
LLM_PROVIDER=anthropic
LLM_MODEL=claude-sonnet-5-5
LLM_API_KEY=sk-ant-...
```

也可以不用 `.env`，直接 `export` 这些环境变量。

### 运行三步

```bash
python steps/step1_react_loop.py
```

```bash
python steps/step2_langgraph_basics.py
```

```bash
python steps/step3_trip_planner.py --demo-rain
```

第 3 步的其它用法：

```bash
python steps/step3_trip_planner.py                                   # 交互式，自己输入回答
python steps/step3_trip_planner.py "我叫小王，2027-03-06 从北京去成都玩 3 天，五星酒店"
python steps/step3_trip_planner.py --thread my-trip                  # 指定行程 ID；Ctrl+C 后用同一个 ID 续跑
python steps/step3_trip_planner.py --thread my-trip --history        # 看这个行程的 checkpoint 历史
python steps/step3_trip_planner.py --mermaid                         # 打印图结构（贴到 mermaid.live）
```

假数据覆盖的航线：上海⇄东京、北京⇄东京、上海⇄大阪、上海⇄成都、北京⇄成都；酒店和攻略覆盖东京、大阪、成都。日期随便填（每天都有航班，价格按日期浮动）。其它城市会返回"假数据里没有"，agent 会如实说明。

### 离线测试（不需要 API Key）

```bash
pytest -q
```

用一个按剧本回答的假模型（`tests/fakes.py`）把三段代码都跑一遍，包括完整的"下雨 → 反问 → 局部重排 → 自动修复 → 确认"流程，并且每次回答前都重建 app 来模拟进程重启后续跑。

## 换成真接口

只改 `trip_planner/mock_api.py`：保持 `search_flights / book_flight / search_hotels / book_hotel / get_city_guide` 这 5 个函数的签名和返回结构不变，把读 JSON 换成调真 API，Key 放环境变量。工具层和图不用动。注意事项（幂等键、超时重试、下单前价格复核）见 `docs/03-trip-planner.md` 第 8 节。

## 第二节课怎么复用

- `llm_provider`：同一套 `LLM_*` 环境变量，`get_chat_model()` 直接用。
- `trip_planner.build_trip_planner(checkpointer=...)`：作为"订旅行"技能挂进个人 agent；遇到 interrupt 把 `payload["text"]` 给用户看，`Command(resume=...)` 继续。
- 记忆（靠窗、四星以上）：调用时传 `known_preferences={"seat": "window", "min_hotel_stars": 4}`，或者直接传组装好的 `request`（跳过 LLM 解析）。
- 后台盯降价：直接调 `trip_planner.mock_api.search_flights()`。

细节见 `trip_planner/__init__.py` 的文档字符串和 `docs/03-trip-planner.md` 第 9 节。
