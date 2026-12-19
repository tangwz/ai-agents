# 第 2 步：LangGraph 基础（约 10 分钟）

文件：`steps/step2_langgraph_basics.py`
同一个 agent、同一套工具、同一个 prompt，只是换成 LangGraph 写。

## 对照表（建议左右分屏讲）

| 第 1 步（手写） | 第 2 步（LangGraph） | 说明 |
|---|---|---|
| `messages` 列表 | `AgentState`，`messages: Annotated[list, add_messages]` | State 是图里流动的数据。`add_messages` 是合并规则：节点返回的消息**追加**，不覆盖 |
| `model.invoke(messages)` | `agent` 节点 | 节点就是普通函数：读 State，返回要更新的字段 |
| `for call in ai.tool_calls: ...` | `tools` 节点（`ToolNode(TOOLS)`） | 按名字分发、包成 ToolMessage、出错也包成消息，跟我们手写的一样 |
| `if not ai.tool_calls: return` | 条件边 `route()` | 同一个判断，只是返回"下一个节点叫什么" |
| `for step in range(max_steps)` | `tools → agent` 回边 + `recursion_limit` | 环在图里是显式的，上限在 config 里 |
| 没有 | `checkpointer` | **新东西**：每个节点执行完自动存一份 State |

## 四个概念，按代码顺序讲

1. **State**：`TypedDict` 定义字段。字段可以带合并规则（reducer），不带就是覆盖。
2. **Node**：`graph.add_node("agent", agent)`。
3. **Edge**：普通边 `add_edge("tools", "agent")`；条件边 `add_conditional_edges("agent", route, ["tools", END])`。
4. **Compile + Checkpointer**：`graph.compile(checkpointer=InMemorySaver())`。调用时传 `thread_id`，同一个 thread 的状态会接着用。

## 现场演示

```bash
python steps/step2_langgraph_basics.py --mermaid   # 贴到 https://mermaid.live 看图
python steps/step2_langgraph_basics.py
```

第二轮用户只说了"酒店换成五星的看看？"——没说城市和日期，模型能答对，是因为 checkpointer 按 `thread_id` 把第一轮的消息存下来了，第二轮调用时 LangGraph 自动把它们读出来。最后会打印这个 thread 存了多少个 checkpoint：每个节点执行完一个。

`stream_mode="updates"` 让每个节点跑完就吐一次输出，这也是第 3 步 CLI 打印执行过程的方式。

## 讲到这里要点出来的

- **图让控制流变得可见**：第 1 步的控制流藏在 for 循环里；现在是节点和边，能画、能单测、能在任意边上插东西（比如"调 book_ 之前先停下"）。
- **checkpoint 不只是"聊天记忆"**：它存的是整张图在每一步的完整状态。所以它还能做两件更重要的事：
  1. **暂停**：图停在某个节点等人回答（interrupt），状态先存着；
  2. **恢复**：进程挂了、重启了，用同一个 thread_id 从断点接着跑。
  这两件事是第 3 步的核心。

## 常见问题

- **为什么不直接用 `create_react_agent` / `create_agent`？** 课上要看清里面是什么。实际项目里简单场景直接用预置的就好，第 3 步这种要自己控制流程的才需要手写图。
- **InMemorySaver 和 SqliteSaver 的区别？** 前者存在内存，进程退出就没了；后者存到文件，第 3 步用它演示"关掉再续跑"。生产一般用 Postgres（`langgraph-checkpoint-postgres`）。
