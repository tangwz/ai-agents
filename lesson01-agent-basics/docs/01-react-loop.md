# 第 1 步：手写 ReAct 循环（约 10 分钟）

文件：`steps/step1_react_loop.py`
依赖：`llm_provider`（模型接入）、`trip_planner/tools.py`（工具）

## 要讲清楚的一句话

> Agent 就是一个循环：模型决定调什么工具 → 程序去调 → 结果喂回模型 → 直到模型不再要工具。

## 代码走读（对着 `react_loop()`）

1. **`llm.bind_tools(TOOLS)`**：把 5 个工具的名字、参数、docstring 转成 JSON schema 发给模型。打开 `trip_planner/tools.py` 给大家看：docstring 写得清楚，模型才调得准。
2. **`messages`**：整个 agent 的"记忆"就是这个列表。System + 用户问题开头，之后不断追加。
3. **Reason**：`ai = model.invoke(messages)`。现在的模型有原生 tool calling，"想"和"决定调什么"一次返回，放在 `ai.tool_calls` 里。
4. **结束条件**：`if not ai.tool_calls: return`。模型不再调工具，就说明它认为可以回答了。
5. **Act + Observe**：按名字找到工具执行，结果包成 `ToolMessage` 追加进去。`tool_call_id` 用来把结果和调用对上（模型可能一次调好几个工具）。
6. **出错也是 Observation**：工具出错不抛给用户，而是把错误文本还给模型，让它自己改参数重试。
7. **`max_steps`**：收敛保护。模型可能一直调工具停不下来，必须有上限。

## 现场演示

```bash
python steps/step1_react_loop.py
```

预期能看到类似的输出（具体调用顺序看模型）：

```
[第 1 步] 调用 search_flights({"origin": "上海", "destination": "东京", "date": "..."})
         ← {"origin": "上海", "destination": "东京", ...
[第 1 步] 调用 search_hotels({"city": "东京", ..., "min_stars": 4})
[第 2 步] 调用 get_city_guide({"city": "东京"})
助手：……
```

可以指出来的点：
- 模型一次返回了多个 tool_calls，是**并行**调用
- 它自己推出了"住到哪天退房"

**再跑两句，各看一个现象：**

```bash
python steps/step1_react_loop.py "下周五从上海去巴黎玩 3 天"
```

假数据里没有巴黎，工具返回 `{"error": ...}`。错误也是一条 Observation，模型看到之后会换个查法，或者如实告诉用户。

```bash
python steps/step1_react_loop.py "我叫小李，下周五从上海去东京，直接帮我订最便宜的那班"
```

它真的调了 `book_flight`，**没有任何人确认过**。这是下一段要解决的问题，一定要让大家亲眼看到。（真模型有时会自己先反问一句，那是运气，不是保证；课前试一下，不稳定就加 `--offline` 演示。）

没有 API Key 或断网时，三条命令都可以加 `--offline`。

## 常见问题

- **"ReAct 不是要输出 Thought/Action/Observation 文本吗？"** 那是早期没有 tool calling 时的写法，靠解析文本。现在 Thought 在模型内部（或者 content 里），Action 是结构化的 tool_calls，Observation 是 ToolMessage。循环结构完全一样。
- **为什么用 LangChain 的模型对象，而不是直接调 OpenAI SDK？** 为了让 OpenAI 格式和 Anthropic 格式写一套代码：两家 tool calling 的请求和响应格式不一样，LangChain 帮我们统一了。循环本身是我们手写的。

## 过渡到第 2 步（1 分钟）

问大家：
1. 刚才它没问就下单了。想在这之前停一下，代码要怎么改？
2. 程序跑到一半挂了，`messages` 在内存里，全没了。
3. 流程越来越复杂（先查再订、订完排行程、排完给人看），全塞在 prompt 里靠模型自觉？

→ 先把这个循环"画"成一张图，再一个一个解决：第 2.5 步解决第 1 个，第 3 步解决后两个。

## 练习 1（课后）

`exercises/ex1_weather_tool.py`：给 agent 加一个查天气的工具。写完运行 `python exercises/ex1_weather_tool.py` 自动验收。
