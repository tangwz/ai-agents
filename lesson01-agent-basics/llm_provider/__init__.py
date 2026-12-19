"""模型接入层：用环境变量切换模型，业务代码不感知是哪家。

三段代码、第二节课的个人 agent 都只调这里的 get_chat_model()。

环境变量（见 .env.example）：
    LLM_PROVIDER     openai | anthropic
    LLM_MODEL        模型名
    LLM_API_KEY      API Key
    LLM_BASE_URL     可选，自定义接口地址（DeepSeek 等兼容 OpenAI 格式的服务就靠它接入）
    LLM_TEMPERATURE  可选
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import find_dotenv, load_dotenv
from langchain_core.language_models.chat_models import BaseChatModel

# 先找当前目录往上的 .env，再找本课目录下的 .env（从别处运行脚本也能读到）
load_dotenv(find_dotenv(usecwd=True))
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

SUPPORTED_PROVIDERS = ("openai", "anthropic")


@dataclass
class LLMConfig:
    provider: str
    model: str
    api_key: str
    base_url: str | None = None
    temperature: float | None = None

    @classmethod
    def from_env(cls) -> "LLMConfig":
        provider = os.getenv("LLM_PROVIDER", "").strip().lower()
        model = os.getenv("LLM_MODEL", "").strip()
        api_key = os.getenv("LLM_API_KEY", "").strip()
        base_url = os.getenv("LLM_BASE_URL", "").strip() or None
        temperature = os.getenv("LLM_TEMPERATURE", "").strip()

        missing = [
            name
            for name, value in [("LLM_PROVIDER", provider), ("LLM_MODEL", model), ("LLM_API_KEY", api_key)]
            if not value
        ]
        if missing:
            raise RuntimeError(
                f"缺少环境变量：{', '.join(missing)}。请先 `cp .env.example .env` 并填写。"
            )
        if provider not in SUPPORTED_PROVIDERS:
            raise RuntimeError(
                f"LLM_PROVIDER={provider!r} 不支持，只能是 {SUPPORTED_PROVIDERS}。"
                "DeepSeek 这类兼容 OpenAI 格式的服务请用 openai，并设置 LLM_BASE_URL。"
            )
        return cls(
            provider=provider,
            model=model,
            api_key=api_key,
            base_url=base_url,
            temperature=float(temperature) if temperature else None,
        )


def get_chat_model(config: LLMConfig | None = None) -> BaseChatModel:
    """按配置返回一个 LangChain 聊天模型。

    返回的对象统一支持 .invoke() / .bind_tools() / .with_structured_output()，
    所以上层代码写一次，OpenAI、Claude、DeepSeek 都能跑。
    """
    config = config or LLMConfig.from_env()
    kwargs: dict = {"model": config.model, "api_key": config.api_key}
    if config.base_url:
        kwargs["base_url"] = config.base_url
    if config.temperature is not None:
        kwargs["temperature"] = config.temperature

    if config.provider == "openai":
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(**kwargs)

    from langchain_anthropic import ChatAnthropic

    return ChatAnthropic(max_tokens=4096, **kwargs)


def structured(llm: BaseChatModel, schema):
    """让模型按 Pydantic schema 输出结构化结果。

    OpenAI 格式统一走 function calling：新版 langchain-openai 默认用 json_schema 模式，
    DeepSeek 等兼容服务大多不支持，function calling 是它们都支持的公约数。
    """
    if type(llm).__name__ == "ChatOpenAI":
        return llm.with_structured_output(schema, method="function_calling")
    return llm.with_structured_output(schema)


def content_text(message) -> str:
    """取消息里的文字。

    OpenAI 格式的 content 是字符串；Anthropic 格式在调工具时 content 是
    [{"type": "text", ...}, {"type": "tool_use", ...}] 这样的列表。
    """
    content = getattr(message, "content", message)
    if isinstance(content, str):
        return content
    parts = []
    for block in content or []:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict) and block.get("type") == "text":
            parts.append(block.get("text", ""))
    return "".join(parts)


__all__ = ["LLMConfig", "get_chat_model", "structured", "content_text", "SUPPORTED_PROVIDERS"]
