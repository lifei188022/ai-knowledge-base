"""LLM 客户端适配层（教材接口）。

将 :mod:`pipeline.model_client` 的 dict 返回封装为 ``(result, usage)`` 元组
接口，并提供一个简单的 ``accumulate_usage`` 累加器，供工作流节点使用。
"""

from __future__ import annotations

import json
import re

from pipeline.model_client import chat as _chat


def chat(prompt: str, system: str = "") -> tuple[str, dict]:
    """调用 LLM 聊天补全，返回 ``(text, usage)`` 元组。

    Args:
        prompt: 用户提示词。
        system: 系统提示词，非空时作为 system 消息加入。

    Returns:
        ``(助手回复文本, usage 字典)``。
    """
    result = _chat(prompt, system=system)
    return result["content"], result["usage"]


def chat_json(prompt: str, system: str = "") -> tuple[dict, dict]:
    """调用 LLM 并要求返回 JSON，返回 ``(parsed_json, usage)`` 元组。

    Args:
        prompt: 用户提示词。
        system: 系统提示词，非空时作为 system 消息加入。

    Returns:
        ``(解析后的 JSON 字典, usage 字典)``。

    Raises:
        ValueError: 返回内容无法解析为 JSON 时抛出。
    """
    full_prompt = (
        prompt + "\n\n请严格输出 JSON（不要 markdown 代码块、不要多余文字）。"
    )
    result = _chat(full_prompt, system=system)
    text = result["content"]
    cleaned = re.sub(r"```(?:json)?", "", text).strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if match:
            parsed = json.loads(match.group())
        else:
            raise ValueError(f"无法解析 LLM 返回的 JSON: {text}") from None
    return parsed, result["usage"]


def accumulate_usage(tracker: dict, usage: dict) -> None:
    """把一次调用的 usage 累加进 cost_tracker 字典（原地修改）。

    Args:
        tracker: cost_tracker 字典，累加 ``prompt_tokens`` 与
            ``completion_tokens``。
        usage: 单次调用的 usage 字典。
    """
    tracker["prompt_tokens"] = tracker.get("prompt_tokens", 0) + int(
        usage.get("prompt_tokens", 0)
    )
    tracker["completion_tokens"] = tracker.get("completion_tokens", 0) + int(
        usage.get("completion_tokens", 0)
    )
