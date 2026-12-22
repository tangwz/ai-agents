# 第 2 步：LangGraph 基础（约 6 分钟）

文件：`steps/step2_langgraph_basics.py`
同一个 agent、同一套工具、同一个 prompt，只是换成 LangGraph 写。

## 对照表（建议左右分屏讲）

| 第 1 步（手写） | 第 2 步（LangGraph） | 说明 |
|---|---|---|
| `messages` 列表 | `AgentState`，`messages: Annotated[list, add_messages]` | State 是图里流动的数据。`add_messages` 是合并规则：节点返回的消息**追加**，不覆盖 |
| `model.invoke(messages)` | `agent` 节点 | 节点就是普通函数：读 State，返回要更新的字段 |
| `for call in ai.tool_calls: ...` | `tools` 节点（`ToolNode(TOOLS, handle_tool_errors=True)`） | 按名字分发、包成 ToolMessage。出错也包成消息，但要自己打开开关，见下面的坑 |
| `if not ai.tool_calls: return` | 条件边 `route()` | 同一个判断，只是返回"下一个节点叫什么" |
| `for step in range(max_steps)` | `tools → agent` 回边 + `recursion_limit` | 环在图里是显式的，上限在 config 里 |
| 没有 | `checkpointer` | **新东西**：图每走一步自动存一份 State |

## 四个概念，按代码顺序讲

1. **State**：`TypedDict` 定义字段。字段可以带合并规则（reducer），不带就是覆盖。
2. **Node**：`graph.add_node("agent", agent)`。
3. **Edge**：普通边 `add_edge("tools", "agent")`；条件边 `add_conditional_edges("agent", route, ["tools", END])`。
4. **Compile + Checkpointer**：`graph.compile(checkpointer=InMemorySaver())`。调用时传 `thread_id`，同一个 thread 的状态会接着用。

## 现场演示

```bash
python steps/step2_langgraph_basics.py --mermaid   # 贴到 https://mermaid.live 看图
python steps/step2_langgraph_basics.py             # 没有 API Key 就加 --offline
```

第二轮用户只说了"酒店换成五星的看看？"——没说城市和日期，模型能答对，是因为 checkpointer 按 `thread_id` 把第一轮的消息存下来了，第二轮调用时 LangGraph 自动把它们读出来。最后会列出这个 thread 的所有 checkpoint：每轮收到输入时存一个（`input`），之后每走一步存一个（`loop`），所以数量比节点执行次数多。

`stream_mode="updates"` 让每个节点跑完就吐一次输出，这也是第 3 步 CLI 打印执行过程的方式。

## 讲到这里要点出来的

- **图让控制流变得可见**：第 1 步的控制流藏在 for 循环里；现在是节点和边，能画、能单测、能在任意边上插东西（比如"调 book_ 之前先停下"，下一步就做）。
- **checkpoint 不只是"聊天记忆"**：它存的是整张图在每一步的完整状态。所以它还能做两件更重要的事：
  1. **暂停**：图停在某个节点等人回答（interrupt），状态先存着；
  2. **恢复**：进程挂了、重启了，用同一个 thread_id 从断点接着跑。
  下一步用第一件，第 3 步两件都用。

- **坑：`ToolNode` 默认不兜底所有错误。** 默认只处理"模型给的参数不对"；工具内部抛异常（比如接口超时）会让整张图崩掉。第 1 步我们手写了 `except Exception`，这里要写 `handle_tool_errors=True` 才是同样的效果。

## 练习 2（课后，或者讲 2.5 步之前现场做）

`exercises/ex2_route.py`：改条件边，让下单先去人工确认。这就是第 2.5 步的前一半，先自己写再看答案。

## 常见问题

- **为什么不直接用 `create_react_agent` / `create_agent`？** 课上要看清里面是什么。实际项目里简单场景直接用预置的就好，第 3 步这种要自己控制流程的才需要手写图。
- **InMemorySaver 和 SqliteSaver 的区别？** 前者存在内存，进程退出就没了；后者存到文件，第 3 步用它演示"关掉再续跑"。生产一般用 Postgres（`langgraph-checkpoint-postgres`）。
