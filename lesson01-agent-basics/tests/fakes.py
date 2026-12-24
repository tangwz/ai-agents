"""离线测试用的假模型：按剧本返回结果，不联网、不需要 API Key。"""

from __future__ import annotations


class ScriptedLLM:
    """chat：依次返回的 AIMessage（给 ReAct 用）
    structured：按 schema 名字排队的结构化输出（给 Trip Planner 用）
    """

    def __init__(self, chat=None, structured=None):
        self.chat = list(chat or [])
        self.structured = {k: list(v) for k, v in (structured or {}).items()}
        self.seen_messages: list[list] = []
        self.seen_prompts: list[tuple[str, str]] = []

    def bind_tools(self, tools):
        return self

    def invoke(self, messages):
        self.seen_messages.append(list(messages))
        return self.chat.pop(0)

    def with_structured_output(self, schema, **kwargs):
        llm = self

        class _Runner:
            def invoke(self, prompt):
                llm.seen_prompts.append((schema.__name__, prompt))
                queue = llm.structured.get(schema.__name__)
                assert queue, f"剧本里没有准备 {schema.__name__} 的输出"
                return queue.pop(0)

        return _Runner()

    def remaining(self) -> dict:
        return {k: len(v) for k, v in self.structured.items() if v}
