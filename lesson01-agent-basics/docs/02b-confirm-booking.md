# 第 2.5 步：下单前停下来问人（约 4 分钟）

文件：`steps/step2_5_confirm_booking.py`
第 2 步的图，只多一个 `confirm` 节点。

## 要讲清楚的一句话

> 有些动作不能让模型自己拍板。在它前面放一个节点，用 `interrupt` 停下来，人点头了再走。

## 先让大家看到问题

```bash
python steps/step1_react_loop.py "我叫小李，下周五从上海去东京，直接帮我订最便宜的那班"
```

终端里会出现 `book_flight(...)`，然后"已经订好"。中间没有任何人确认过航班和价格。

## 改了什么

```
第 2 步：    agent → tools → agent …
第 2.5 步：  agent → confirm ⏸ → tools → agent …     （只有 book_ 工具才走 confirm）
```

1. **条件边 `route()` 多一个去处**：工具调用里有 `SIDE_EFFECT_TOOLS`（`book_flight`、`book_hotel`）就去 `confirm`，否则照旧。
2. **`confirm` 节点**：`interrupt({...})` 让整张图停在这里，状态存进 checkpoint。人回答后用 `Command(resume=...)` 继续：
   - 同意 → 去 `tools`，真的下单；
   - 不同意 → 回 `agent`，把"用户没同意"告诉模型，让它换个办法。

## 现场演示

```bash
python steps/step2_5_confirm_booking.py
```

跑两次：第一次直接按回车或者说"太贵了"，确认没有下单；第二次输入 `y`。

## 可以指出来的点

- **为什么用代码拦，不在 prompt 里写"下单前先问用户"？** prompt 是请求，模型可能不照做；条件边是代码，一定会走。
- **拒绝时为什么要造 `ToolMessage`？** 模型发出的每个 tool_call 都要有对应的结果，少一条，下次调模型就会报错。
- **为什么一定要 checkpointer？** 停下来的时候程序可能会退出，状态得有地方放。

## 过渡到第 3 步

现在能拦住下单了。但用户的需求往往不止一步：查机票、订酒店、排三天行程，排完又说"第二天下雨了"。这时候要管的是整个流程，而不只是一个工具。
