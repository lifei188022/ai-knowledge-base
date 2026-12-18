"""LLM provider 客户端封装。

提供 OpenAI 兼容的聊天补全接口，支持失败自动重试（指数退避）。
仅依赖 ``httpx`` 与标准库。
"""

from __future__ import annotations

import json
import logging
import os
import re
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

# 价格表：元 / 百万 tokens（输入 / 输出）
_PRICES_CNY_PER_MILLION: dict[str, dict[str, float]] = {
    "deepseek": {"input": 1.0, "output": 2.0},
    "qwen": {"input": 4.0, "output": 12.0},
    "openai": {"input": 150.0, "output": 600.0},
}


class ProviderError(RuntimeError):
    """LLM 调用失败（重试耗尽）。"""


@dataclass
class Provider:
    """LLM provider 配置。"""

    api_key: str
    base_url: str
    model: str
    name: str = "openai"


def _resolve_credentials(
    api_key: str | None = None,
    provider: str | None = None,
) -> tuple[str, str, str, str]:
    """按优先级解析 API Key 及对应的 provider 名称、默认 base_url 与 model。

    Args:
        api_key: 显式传入的 API Key。
        provider: 显式指定的 provider 名称（deepseek/qwen/openai），优先级
            高于 ``LLM_PROVIDER`` 环境变量。

    Returns:
        ``(api_key, provider_name, default_base_url, default_model)`` 四元组。

    Raises:
        ValueError: 未找到任何 API Key 或 provider 非法时抛出。
    """
    if provider is not None:
        provider = provider.strip().lower()
        if provider not in _PROVIDER_CONFIG:
            raise ValueError(
                "无效的 provider: %s（可选 deepseek/qwen/openai）" % provider
            )

    if api_key:
        name = provider or "openai"
        _, base, model = _PROVIDER_CONFIG[name]
        return api_key, name, base, model

    name = provider or os.getenv("LLM_PROVIDER", "").strip().lower()
    if name:
        if name not in _PROVIDER_CONFIG:
            raise ValueError(
                "无效的 LLM_PROVIDER: %s（可选 deepseek/qwen/openai）" % name
            )
        env_name, base, model = _PROVIDER_CONFIG[name]
        value = os.getenv(env_name)
        if not value:
            raise ValueError("provider=%s 需要设置 %s" % (name, env_name))
        return value, name, base, model

    candidates = (
        ("openai", "LLM_API_KEY", DEFAULT_BASE_URL, DEFAULT_MODEL),
        ("deepseek", "DEEPSEEK_API_KEY", DEEPSEEK_BASE_URL, DEEPSEEK_MODEL),
        ("qwen", "QWEN_API_KEY", QWEN_BASE_URL, QWEN_MODEL),
        ("openai", "OPENAI_API_KEY", OPENAI_BASE_URL, OPENAI_MODEL),
    )
    for name, env_name, base, model in candidates:
        value = os.getenv(env_name)
        if value:
            return value, name, base, model

    raise ValueError(
        "缺少 API Key：请设置 LLM_API_KEY / DEEPSEEK_API_KEY / "
        "QWEN_API_KEY / OPENAI_API_KEY"
    )


def create_provider(
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    provider: str | None = None,
) -> Provider:
    """创建 LLM provider 配置。

    Args:
        api_key: API 密钥，缺省时按 provider 或环境变量解析。
        base_url: 接口基地址，缺省时读取 ``LLM_BASE_URL`` /
            ``DEEPSEEK_BASE_URL`` / ``QWEN_BASE_URL``，最后回退到 provider 默认值。
        model: 模型名，缺省时读取 ``LLM_MODEL`` / ``DEEPSEEK_MODEL`` /
            ``QWEN_MODEL``，最后回退到 provider 默认值。
        provider: provider 名称（deepseek/qwen/openai），缺省时读取
            ``LLM_PROVIDER``，最后按可用 API Key 自动推断。

    Returns:
        配置好的 :class:`Provider` 对象。

    Raises:
        ValueError: 未提供 API Key 或 provider 非法时抛出。
    """
    key, provider_name, default_base, default_model = _resolve_credentials(
        api_key, provider
    )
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
        name=provider_name,
    )


class CostTracker:
    """追踪 LLM 调用的 token 消耗与估算成本。

    Attributes:
        _usage: 按 provider 聚合的用量统计，结构为
            ``{provider: {"calls": int, "input_tokens": int, "output_tokens": int}}``。
    """

    def __init__(self) -> None:
        self._usage: dict[str, dict[str, int]] = {}

    def record(self, usage: dict, provider: str) -> None:
        """记录一次 API 调用的 token 用量。

        Args:
            usage: API 返回的 usage 字典，需含 ``prompt_tokens`` 与
                ``completion_tokens`` 字段。
            provider: provider 名称（deepseek / qwen / openai）。
        """
        prompt = int(usage.get("prompt_tokens", 0))
        completion = int(usage.get("completion_tokens", 0))
        entry = self._usage.setdefault(
            provider, {"calls": 0, "input_tokens": 0, "output_tokens": 0}
        )
        entry["calls"] += 1
        entry["input_tokens"] += prompt
        entry["output_tokens"] += completion

    def estimated_cost(self, provider: str) -> float:
        """返回指定 provider 的估算成本（元）。

        Args:
            provider: provider 名称。

        Returns:
            按价格表（元/百万 tokens）线性计算的估算成本，未记录或无价格
            时返回 0.0。
        """
        entry = self._usage.get(provider)
        prices = _PRICES_CNY_PER_MILLION.get(provider)
        if not entry or not prices:
            return 0.0
        input_cost = entry["input_tokens"] / 1_000_000 * prices["input"]
        output_cost = entry["output_tokens"] / 1_000_000 * prices["output"]
        return input_cost + output_cost

    def report(self, provider: str | None = None) -> None:
        """打印成本报告到标准输出。

        Args:
            provider: 只报告指定 provider；缺省报告全部 provider 及总成本。
        """
        if provider is not None:
            self._print_entry(provider)
            return
        total = 0.0
        for name in sorted(self._usage):
            self._print_entry(name)
            total += self.estimated_cost(name)
        print(f"成本报告：总计 {total:.6f} 元")

    def _print_entry(self, provider: str) -> None:
        """打印单个 provider 的用量与成本。"""
        entry = self._usage.get(provider)
        if not entry:
            return
        print(
            f"成本报告[{provider}]：{entry['calls']} 次调用，"
            f"输入 {entry['input_tokens']} tokens，"
            f"输出 {entry['output_tokens']} tokens，"
            f"估算成本 {self.estimated_cost(provider):.6f} 元"
        )


tracker = CostTracker()


def chat(
    prompt: str,
    system: str = "",
    provider: Provider | None = None,
    max_retries: int = MAX_RETRIES,
    *,
    temperature: float = 0.2,
    timeout: float = 60.0,
) -> dict:
    """调用 LLM 聊天补全，失败时按指数退避重试。

    Args:
        prompt: 用户提示词。
        system: 系统提示词，非空时作为 system 消息加入。
        provider: :class:`Provider` 配置，缺省时自动创建。
        max_retries: 最大重试次数。
        temperature: 采样温度。
        timeout: 单次请求超时（秒）。

    Returns:
        字典，含 ``content``（助手回复文本）与 ``usage``（token 用量）。

    Raises:
        ProviderError: 重试耗尽后仍失败。
        ValueError: 缺省 provider 且无可用 API Key 时抛出。
    """
    if provider is None:
        provider = create_provider()

    messages: list[dict[str, str]] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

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
            usage = data.get("usage") or {}
            tracker.record(usage, provider.name)
            content = data["choices"][0]["message"]["content"].strip()
            return {"content": content, "usage": usage}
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


def chat_json(
    prompt: str,
    system: str = "",
    provider: Provider | None = None,
    max_retries: int = MAX_RETRIES,
    *,
    temperature: float = 0.2,
    timeout: float = 60.0,
) -> dict:
    """调用 LLM 并要求其返回 JSON，解析为字典。

    Args:
        prompt: 用户提示词。
        system: 系统提示词，非空时作为 system 消息加入。
        provider: :class:`Provider` 配置，缺省时自动创建。
        max_retries: 最大重试次数。
        temperature: 采样温度。
        timeout: 单次请求超时（秒）。

    Returns:
        解析后的 JSON 字典。

    Raises:
        ProviderError: 重试耗尽后仍失败。
        ValueError: 返回内容无法解析为 JSON 时抛出。
    """
    full_prompt = (
        prompt + "\n\n请严格输出 JSON（不要 markdown 代码块、不要多余文字）。"
    )
    result = chat(
        full_prompt,
        system=system,
        provider=provider,
        max_retries=max_retries,
        temperature=temperature,
        timeout=timeout,
    )
    text = result["content"]
    cleaned = re.sub(r"```(?:json)?", "", text).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if match:
            return json.loads(match.group())
        raise ValueError(f"无法解析 LLM 返回的 JSON: {text}") from None
