"""模型接入层：用环境变量切换模型，业务代码不感知是哪家。

几段代码、第二节课的个人 agent 都只调这里的 get_chat_model()。

环境变量（见 .env.example）：
    LLM_PROVIDER     openai | anthropic
    LLM_MODEL        模型名
    LLM_API_KEY      API Key
    LLM_BASE_URL     可选，自定义接口地址（DeepSeek 等兼容 OpenAI 格式的服务就靠它接入）
    LLM_REASONING_EFFORT  可选，思考强度，仅 openai 格式。DeepSeek 要填 none（原因见 .env.example）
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

# LLM_BASE_URL 留空时明确用官方地址。不写明的话，SDK 会去读系统里的
# OPENAI_BASE_URL / ANTHROPIC_BASE_URL，请求可能悄悄发到别的地方。
OFFICIAL_BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
}


@dataclass
class LLMConfig:
    provider: str
    model: str
    api_key: str
    base_url: str | None = None
    temperature: float | None = None
    reasoning_effort: str | None = None

    @classmethod
    def from_env(cls) -> "LLMConfig":
        provider = os.getenv("LLM_PROVIDER", "").strip().lower()
        model = os.getenv("LLM_MODEL", "").strip()
        api_key = os.getenv("LLM_API_KEY", "").strip()
        base_url = os.getenv("LLM_BASE_URL", "").strip() or None
        temperature = os.getenv("LLM_TEMPERATURE", "").strip()
        reasoning_effort = os.getenv("LLM_REASONING_EFFORT", "").strip().lower() or None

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
        if reasoning_effort and provider != "openai":
            raise RuntimeError("LLM_REASONING_EFFORT 只用于 openai 格式，LLM_PROVIDER=anthropic 时请留空。")
        return cls(
            provider=provider,
            model=model,
            api_key=api_key,
            base_url=base_url,
            temperature=float(temperature) if temperature else None,
            reasoning_effort=reasoning_effort,
        )


def get_chat_model(config: LLMConfig | None = None) -> BaseChatModel:
    """按配置返回一个 LangChain 聊天模型。

    返回的对象统一支持 .invoke() / .bind_tools() / .with_structured_output()，
    所以上层代码写一次，OpenAI、Claude、DeepSeek 都能跑。
    """
    config = config or LLMConfig.from_env()
    kwargs: dict = {
        "model": config.model,
        "api_key": config.api_key,
        "base_url": config.base_url or OFFICIAL_BASE_URLS[config.provider],
    }
    if config.temperature is not None:
        kwargs["temperature"] = config.temperature

    if config.provider == "openai":
        from langchain_openai import ChatOpenAI

        if config.reasoning_effort:
            kwargs["reasoning_effort"] = config.reasoning_effort
        return ChatOpenAI(**kwargs)

    from langchain_anthropic import ChatAnthropic

    # 新的 Claude 模型会先思考再回答，思考也算在 max_tokens 里，给少了会被截断
    return ChatAnthropic(max_tokens=16000, **kwargs)


def structured(llm: BaseChatModel, schema):
    """让模型按 Pydantic schema 输出结构化结果。

    两种格式走的路不一样：
    - OpenAI 格式用 function calling：json_schema 模式不是每家兼容服务都有，function calling 更通用。
    - Claude 用 json_schema（官方的 structured outputs）：function calling 模式要"强制调用某个工具"，
      Claude 5.5 / 5.6 的 Opus、Sonnet 不接受强制调用，会返回 400。
    """
    method = {"ChatOpenAI": "function_calling", "ChatAnthropic": "json_schema"}.get(type(llm).__name__)
    if method:
        return llm.with_structured_output(schema, method=method)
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
