"""LLM provider 客户端封装。

提供 OpenAI 兼容的聊天补全接口，支持失败自动重试（指数退避）。
仅依赖 ``httpx`` 与标准库。
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass

import httpx

logger = logging.getLogger(__name__)

OPENAI_BASE_URL = "https://api.openai.com/v1"
OPENAI_MODEL = "gpt-4o-mini"
DEEPSEEK_BASE_URL = "https://api.deepseek.com/v1"
DEEPSEEK_MODEL = "deepseek-chat"
QWEN_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
QWEN_MODEL = "qwen-plus"

DEFAULT_BASE_URL = os.getenv("LLM_BASE_URL", OPENAI_BASE_URL)
DEFAULT_MODEL = os.getenv("LLM_MODEL", OPENAI_MODEL)
MAX_RETRIES = 3
RETRY_BACKOFF = 2.0
RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})

# LLM_PROVIDER 取值 -> (API Key 环境变量名, base_url, model)
_PROVIDER_CONFIG = {
    "deepseek": ("DEEPSEEK_API_KEY", DEEPSEEK_BASE_URL, DEEPSEEK_MODEL),
    "qwen": ("QWEN_API_KEY", QWEN_BASE_URL, QWEN_MODEL),
    "openai": ("OPENAI_API_KEY", OPENAI_BASE_URL, OPENAI_MODEL),
}


class ProviderError(RuntimeError):
    """LLM 调用失败（重试耗尽）。"""


@dataclass
class Provider:
    """LLM provider 配置。"""

    api_key: str
    base_url: str
    model: str


def _resolve_credentials(
    api_key: str | None,
) -> tuple[str, str, str]:
    """按优先级解析 API Key 及对应的默认 base_url 与 model。

    Args:
        api_key: 显式传入的 API Key。

    Returns:
        ``(api_key, default_base_url, default_model)`` 三元组。

    Raises:
        ValueError: 未找到任何 API Key 时抛出。
    """
    if api_key:
        return api_key, DEFAULT_BASE_URL, DEFAULT_MODEL

    provider = os.getenv("LLM_PROVIDER", "").strip().lower()
    if provider:
        if provider not in _PROVIDER_CONFIG:
            raise ValueError(
                "无效的 LLM_PROVIDER: %s（可选 deepseek/qwen/openai）" % provider
            )
        env_name, default_base, default_model = _PROVIDER_CONFIG[provider]
        value = os.getenv(env_name)
        if not value:
            raise ValueError("LLM_PROVIDER=%s 需要设置 %s" % (provider, env_name))
        return value, default_base, default_model

    candidates = (
        ("LLM_API_KEY", DEFAULT_BASE_URL, DEFAULT_MODEL),
        ("DEEPSEEK_API_KEY", DEEPSEEK_BASE_URL, DEEPSEEK_MODEL),
        ("QWEN_API_KEY", QWEN_BASE_URL, QWEN_MODEL),
        ("OPENAI_API_KEY", OPENAI_BASE_URL, OPENAI_MODEL),
    )
    for env_name, default_base, default_model in candidates:
        value = os.getenv(env_name)
        if value:
            return value, default_base, default_model

    raise ValueError(
        "缺少 API Key：请设置 LLM_API_KEY / DEEPSEEK_API_KEY / "
        "QWEN_API_KEY / OPENAI_API_KEY"
    )


def create_provider(
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
) -> Provider:
    """创建 LLM provider 配置。

    Args:
        api_key: API 密钥，缺省时先按 ``LLM_PROVIDER`` 选择 provider，
            否则按优先级读取 ``LLM_API_KEY``、``DEEPSEEK_API_KEY``、
            ``QWEN_API_KEY``、``OPENAI_API_KEY``。
        base_url: 接口基地址，缺省时读取 ``LLM_BASE_URL`` /
            ``DEEPSEEK_BASE_URL`` / ``QWEN_BASE_URL``，最后回退到 provider 默认值。
        model: 模型名，缺省时读取 ``LLM_MODEL`` / ``DEEPSEEK_MODEL`` /
            ``QWEN_MODEL``，最后回退到 provider 默认值。

    Returns:
        配置好的 :class:`Provider` 对象。

    Raises:
        ValueError: 未提供 API Key 时抛出。
    """
    key, default_base, default_model = _resolve_credentials(api_key)
    resolved_base = (
        base_url
        or os.getenv("LLM_BASE_URL")
        or os.getenv("DEEPSEEK_BASE_URL")
        or os.getenv("QWEN_BASE_URL")
        or default_base
    )
    resolved_model = (
        model
        or os.getenv("LLM_MODEL")
        or os.getenv("DEEPSEEK_MODEL")
        or os.getenv("QWEN_MODEL")
        or default_model
    )
    return Provider(
        api_key=key,
        base_url=resolved_base.rstrip("/"),
        model=resolved_model,
    )


def chat_with_retry(
    provider: Provider,
    messages: list[dict[str, str]],
    *,
    temperature: float = 0.2,
    max_retries: int = MAX_RETRIES,
    timeout: float = 60.0,
) -> str:
    """调用 LLM 聊天补全，失败时按指数退避重试。

    Args:
        provider: :class:`Provider` 配置。
        messages: 消息列表，每项含 ``role`` 与 ``content``。
        temperature: 采样温度。
        max_retries: 最大重试次数。
        timeout: 单次请求超时（秒）。

    Returns:
        助手回复的文本内容。

    Raises:
        ProviderError: 重试耗尽后仍失败。
    """
    url = f"{provider.base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {provider.api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": provider.model,
        "messages": messages,
        "temperature": temperature,
    }

    last_error: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            with httpx.Client(timeout=timeout) as client:
                response = client.post(url, headers=headers, json=payload)
            if response.status_code in RETRYABLE_STATUSES:
                raise RuntimeError(f"HTTP {response.status_code}")
            response.raise_for_status()
            data = response.json()
            return data["choices"][0]["message"]["content"].strip()
        except (
            httpx.HTTPError,
            KeyError,
            IndexError,
            TypeError,
            ValueError,
            RuntimeError,
        ) as exc:
            last_error = exc
            logger.warning(
                "LLM 调用失败（第 %d/%d 次）: %s",
                attempt + 1,
                max_retries + 1,
                exc,
            )
            if attempt < max_retries:
                time.sleep(RETRY_BACKOFF * (2 ** attempt))
    raise ProviderError(f"LLM 调用失败: {last_error}") from last_error
