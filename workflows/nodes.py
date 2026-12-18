"""LangGraph 工作流节点函数。

5 个节点：collect → analyze → organize → review → save。
每个节点是接收 :class:`~workflows.state.KBState`、返回部分状态更新的函数。
"""

from __future__ import annotations

import json
import logging
import re
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from workflows.model_client import accumulate_usage, chat, chat_json
from workflows.state import KBState

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parents[1]
ARTICLES_DIR = BASE_DIR / "knowledge" / "articles"
INDEX_PATH = ARTICLES_DIR / "index.json"

GITHUB_SEARCH_URL = "https://api.github.com/search/repositories"
GITHUB_TOPICS = ["llm", "agent", "ai"]
USER_AGENT = "ai-knowledge-base-workflow"
COLLECT_LIMIT = 10
SCORE_THRESHOLD = 0.6
REVIEW_DIMENSIONS = ("摘要质量", "标签准确", "分类合理", "一致性")


def _to_float(value: object, default: float = 0.0) -> float:
    """把值规约到 0-1 的 float，非法值返回 default。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return max(0.0, min(1.0, number))


def _collect_github(limit: int) -> list[dict]:
    """通过 GitHub Search API 采集 AI 相关仓库（按 URL 去重）。

    Args:
        limit: 每个主题采集条数上限。

    Returns:
        结构化条目列表，每项含 title/url/summary/tags。
    """
    items: list[dict] = []
    seen: set[str] = set()
    for topic in GITHUB_TOPICS:
        url = (
            f"{GITHUB_SEARCH_URL}?q={urllib.parse.quote('topic:' + topic)}"
            f"&sort=stars&order=desc&per_page={limit}"
        )
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/vnd.github+json",
            },
        )
        with urllib.request.urlopen(request, timeout=15) as response:
            data = json.loads(response.read().decode("utf-8"))
        for repo in data.get("items", []):
            repo_url = repo.get("html_url", "")
            if not repo_url or repo_url in seen:
                continue
            seen.add(repo_url)
            items.append(
                {
                    "title": repo.get("full_name", ""),
                    "url": repo_url,
                    "summary": repo.get("description") or "",
                    "tags": list(repo.get("topics", [])),
                }
            )
    return items


def _revise_with_feedback(item: dict, feedback: str, tracker: dict) -> dict:
    """根据审核反馈调用 LLM 定向修正条目。

    Args:
        item: 待修正的条目字典。
        feedback: 审核反馈意见。
        tracker: cost_tracker 字典，原地累加 usage。

    Returns:
        修正后的条目字典。
    """
    prompt = (
        "根据审核反馈修正以下条目的摘要与标签，输出 JSON：\n"
        '{"summary": "修正后的中文摘要", "tags": ["标签"]}\n\n'
        f"审核反馈: {feedback}\n"
        f"原始条目: {json.dumps(item, ensure_ascii=False)}"
    )
    parsed, usage = chat_json(prompt, system="你是知识条目修订助手。")
    accumulate_usage(tracker, usage)
    item["summary"] = parsed.get("summary", item.get("summary", ""))
    item["tags"] = parsed.get("tags", item.get("tags", [])) or item.get("tags", [])
    return item


def _slug(title: str) -> str:
    """把标题转换为文件名 slug。"""
    slug = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "-", title).strip("-")
    return slug or "item"


def _utc_now_iso() -> str:
    """返回 UTC 时间的 ISO 8601 字符串。"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _update_index(articles: list[dict]) -> None:
    """更新 index.json 索引文件。"""
    items = [
        {
            "title": article.get("title", ""),
            "source_url": article.get("url", ""),
            "tags": article.get("tags", []),
        }
        for article in articles
    ]
    index = {"updated_at": _utc_now_iso(), "items": items}
    INDEX_PATH.write_text(
        json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    logger.info("已更新索引: %s（%d 条）", INDEX_PATH, len(items))


def collect_node(state: KBState) -> dict:
    """采集节点：调用 GitHub Search API 采集 AI 相关仓库。

    Args:
        state: 共享状态。

    Returns:
        部分状态更新，含 ``sources``。
    """
    print("[collect_node] 开始采集 GitHub AI 仓库")
    try:
        sources = _collect_github(COLLECT_LIMIT)
    except (OSError, ValueError) as exc:
        logger.warning("GitHub 采集失败: %s", exc)
        sources = []
    logger.info("采集到 %d 条", len(sources))
    return {"sources": sources}


def analyze_node(state: KBState) -> dict:
    """分析节点：用 LLM 对每条数据生成中文摘要、标签与评分。

    Args:
        state: 共享状态。

    Returns:
        部分状态更新，含 ``analyses`` 与 ``cost_tracker``。
    """
    print("[analyze_node] 开始 LLM 分析")
    tracker = dict(state.get("cost_tracker", {}))
    analyses: list[dict] = []
    for item in state.get("sources", []):
        prompt = (
            "你是 AI 技术内容分析助手。请分析以下内容，输出 JSON：\n"
            '{"summary": "中文摘要", "tags": ["标签"], "score": 0.0-1.0}\n\n'
            f"标题: {item.get('title', '')}\n"
            f"描述: {item.get('summary', '')}"
        )
        parsed, usage = chat_json(prompt, system="你是 AI 技术内容分析助手。")
        accumulate_usage(tracker, usage)
        analyses.append(
            {
                "title": item.get("title", ""),
                "url": item.get("url", ""),
                "summary": parsed.get("summary", item.get("summary", "")),
                "tags": parsed.get("tags", []) or ["llm"],
                "score": _to_float(parsed.get("score"), 0.5),
            }
        )
    logger.info("分析完成 %d 条", len(analyses))
    return {"analyses": analyses, "cost_tracker": tracker}


def organize_node(state: KBState) -> dict:
    """整理节点：过滤低分条目、按 URL 去重、必要时 LLM 修正。

    Args:
        state: 共享状态。

    Returns:
        部分状态更新，含 ``articles`` 与 ``cost_tracker``。
    """
    print("[organize_node] 开始整理与去重")
    tracker = dict(state.get("cost_tracker", {}))
    iteration = state.get("iteration", 0)
    feedback = state.get("review_feedback", "")
    seen: set[str] = set()
    articles: list[dict] = []
    for item in state.get("analyses", []):
        url = item.get("url", "")
        if not url or url in seen:
            continue
        if _to_float(item.get("score"), 0.0) < SCORE_THRESHOLD:
            continue
        seen.add(url)
        if iteration > 0 and feedback:
            item = _revise_with_feedback(item, feedback, tracker)
        articles.append(item)
    logger.info("整理后保留 %d 条", len(articles))
    return {"articles": articles, "cost_tracker": tracker}


def review_node(state: KBState) -> dict:
    """审核节点：LLM 四维度评分；iteration >= 2 强制通过。

    Args:
        state: 共享状态。

    Returns:
        部分状态更新，含 ``review_passed``、``review_feedback``、
        ``iteration`` 与 ``cost_tracker``。
    """
    print("[review_node] 开始质量审核")
    tracker = dict(state.get("cost_tracker", {}))
    iteration = state.get("iteration", 0)
    next_iteration = iteration + 1

    if iteration >= 2:
        logger.info("iteration=%d，强制通过", iteration)
        return {
            "review_passed": True,
            "review_feedback": "",
            "iteration": next_iteration,
        }

    articles = state.get("articles", [])
    if not articles:
        return {
            "review_passed": True,
            "review_feedback": "",
            "iteration": next_iteration,
        }

    prompt = (
        "你是知识条目审核员。从摘要质量、标签准确、分类合理、一致性"
        "四个维度审核以下条目，输出 JSON：\n"
        '{"passed": true/false, "overall_score": 0.0-1.0, '
        '"feedback": "审核意见", "scores": {'
        '"摘要质量": 0.0-1.0, "标签准确": 0.0-1.0, '
        '"分类合理": 0.0-1.0, "一致性": 0.0-1.0}}\n\n'
        f"条目: {json.dumps(articles, ensure_ascii=False)}"
    )
    parsed, usage = chat_json(prompt, system="你是知识条目审核员。")
    accumulate_usage(tracker, usage)
    overall = _to_float(parsed.get("overall_score"), 0.0)
    passed = bool(parsed.get("passed", False)) or overall >= SCORE_THRESHOLD
    feedback = "" if passed else str(parsed.get("feedback", "请改进条目质量。"))
    logger.info("审核：overall=%.2f passed=%s", overall, passed)
    return {
        "review_passed": passed,
        "review_feedback": feedback,
        "iteration": next_iteration,
        "cost_tracker": tracker,
    }


def save_node(state: KBState) -> dict:
    """保存节点：把 articles 写入 JSON 文件并更新 index.json。

    Args:
        state: 共享状态。

    Returns:
        空的部分状态更新。
    """
    print("[save_node] 开始保存")
    articles = state.get("articles", [])
    ARTICLES_DIR.mkdir(parents=True, exist_ok=True)
    for article in articles:
        path = ARTICLES_DIR / f"{_slug(article.get('title', 'item'))}.json"
        path.write_text(
            json.dumps(article, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    _update_index(articles)
    return {}
