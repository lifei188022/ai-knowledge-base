"""Router 路由模式：两层意图分类。

第一层关键词快速匹配（零成本、不调 LLM），第二层 LLM 分类兜底（处理模糊意图）。
统一入口 :func:`route` 将用户查询分发到三种处理器：

- ``github_search``：调用 GitHub Search API 搜索开源项目
- ``knowledge_query``：从本地 ``knowledge/articles`` 检索
- ``general_chat``：调用 LLM 直接回答

用法::

    python patterns/router.py
"""

from __future__ import annotations

import json
import logging
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from pipeline.model_client import chat, chat_json  # noqa: E402

logger = logging.getLogger(__name__)

ARTICLES_DIR = BASE_DIR / "knowledge" / "articles"

GITHUB_SEARCH_URL = "https://api.github.com/search/repositories"
USER_AGENT = "ai-knowledge-base-router"
GITHUB_TIMEOUT = 15

VALID_INTENTS = frozenset({"github_search", "knowledge_query", "general_chat"})

GITHUB_KEYWORDS = ("github", "搜", "搜索", "仓库", "项目", "开源", "repo")
KNOWLEDGE_KEYWORDS = ("知识库", "文章", "查询", "检索", "库里", "知识点")

GITHUB_STOP_WORDS = ("搜索", "搜", "github", "项目", "仓库", "开源", "帮我", "找")
KNOWLEDGE_STOP_WORDS = (
    "知识库",
    "文章",
    "查询",
    "检索",
    "库里",
    "有没有",
    "关于",
    "相关",
    "什么",
    "帮我",
    "看看",
    "找",
)


def _classify_by_keyword(query: str) -> str | None:
    """第一层：关键词快速匹配，返回意图名或 None。

    Args:
        query: 用户查询文本。

    Returns:
        命中的意图名；未命中返回 None。
    """
    lowered = query.lower()
    if any(keyword in lowered for keyword in GITHUB_KEYWORDS):
        return "github_search"
    if any(keyword in query for keyword in KNOWLEDGE_KEYWORDS):
        return "knowledge_query"
    return None


def _classify_by_llm(query: str) -> str:
    """第二层：LLM 分类兜底，返回意图名。

    Args:
        query: 用户查询文本。

    Returns:
        意图名；LLM 调用失败时回退 ``general_chat``。
    """
    prompt = (
        "你是意图分类器。判断用户查询属于以下哪种意图，只输出 JSON：\n"
        '{"intent": "github_search"}：想搜索 GitHub 上的开源项目；\n'
        '{"intent": "knowledge_query"}：想查询本地知识库里的文章；\n'
        '{"intent": "general_chat"}：普通对话或其它问题。\n'
        f"用户查询: {query}"
    )
    try:
        result = chat_json(prompt)
    except (ValueError, RuntimeError) as exc:
        logger.warning("意图分类失败，回退 general_chat: %s", exc)
        return "general_chat"
    intent = result.get("intent", "general_chat")
    return intent if intent in VALID_INTENTS else "general_chat"


def _extract_search_term(query: str) -> str:
    """从查询中剔除意图触发词，得到 GitHub 搜索关键词。

    Args:
        query: 用户查询文本。

    Returns:
        清理后的搜索关键词。
    """
    term = query
    for word in GITHUB_STOP_WORDS:
        term = term.replace(word, " ")
    term = " ".join(term.split())
    return term or query


def _handle_github_search(query: str) -> str:
    """调用 GitHub Search API 搜索仓库并格式化结果。

    Args:
        query: 用户查询文本。

    Returns:
        搜索结果的多行字符串。
    """
    term = _extract_search_term(query)
    url = (
        f"{GITHUB_SEARCH_URL}?q={urllib.parse.quote(term)}"
        "&sort=stars&order=desc&per_page=5"
    )
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(request, timeout=GITHUB_TIMEOUT) as response:
        data = json.loads(response.read().decode("utf-8"))
    items = data.get("items", [])
    if not items:
        return "GitHub 上未找到相关项目。"
    lines = [
        f"- {item['full_name']}（★{item.get('stargazers_count', 0)}）"
        f" - {item.get('description') or '无描述'}"
        for item in items
    ]
    return "GitHub 搜索结果：\n" + "\n".join(lines)


def _load_articles() -> list[dict]:
    """扫描 ``knowledge/articles`` 目录，返回文章字典列表。

    Returns:
        文章字典列表（无效文件被跳过）。
    """
    articles: list[dict] = []
    if not ARTICLES_DIR.exists():
        return articles
    for path in sorted(ARTICLES_DIR.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            logger.warning("读取文章失败: %s", path)
            continue
        if isinstance(data, dict):
            articles.append(data)
    return articles


def _extract_keywords(query: str) -> list[str]:
    """从查询中提取匹配关键词（英文/数字 token 与中文片段）。

    Args:
        query: 用户查询文本。

    Returns:
        长度不小于 2 的关键词列表。
    """
    text = query
    for word in sorted(KNOWLEDGE_STOP_WORDS, key=len, reverse=True):
        text = text.replace(word, " ")
    tokens = re.findall(r"[a-zA-Z0-9_-]+|[\u4e00-\u9fff]+", text)
    return [token for token in tokens if len(token) >= 2]


def _handle_knowledge_query(query: str) -> str:
    """在本地知识库中检索相关内容。

    Args:
        query: 用户查询文本。

    Returns:
        检索结果的多行字符串。
    """
    articles = _load_articles()
    if not articles:
        return "知识库暂无内容。"
    keywords = _extract_keywords(query)
    if not keywords:
        return "请提供更具体的关键词。"

    scored: list[tuple[int, dict]] = []
    for article in articles:
        text = " ".join(
            [
                str(article.get("title", "")),
                str(article.get("summary", "")),
                " ".join(article.get("tags", []) or []),
            ]
        ).lower()
        score = sum(1 for keyword in keywords if keyword.lower() in text)
        if score:
            scored.append((score, article))

    if not scored:
        return "未在知识库中找到相关内容。"
    scored.sort(key=lambda pair: pair[0], reverse=True)
    lines = [
        f"- {article['title']}（{article.get('source', '')}）"
        for _, article in scored[:5]
    ]
    return "在知识库中找到以下相关内容：\n" + "\n".join(lines)


def _handle_general_chat(query: str) -> str:
    """调用 LLM 直接回答。

    Args:
        query: 用户查询文本。

    Returns:
        LLM 的回复文本。
    """
    return chat(query)["content"]


HANDLERS = {
    "github_search": _handle_github_search,
    "knowledge_query": _handle_knowledge_query,
    "general_chat": _handle_general_chat,
}


def classify_intent(query: str) -> str:
    """两层意图分类：关键词快速匹配优先，LLM 分类兜底。

    Args:
        query: 用户查询文本。

    Returns:
        意图名（github_search / knowledge_query / general_chat）。
    """
    intent = _classify_by_keyword(query)
    if intent is not None:
        return intent
    return _classify_by_llm(query)


def route(query: str) -> str:
    """路由器入口：分类意图并调用对应处理器。

    Args:
        query: 用户查询文本。

    Returns:
        对应处理器的字符串结果。
    """
    intent = classify_intent(query)
    print(f"[Router] 意图: {intent}")
    return HANDLERS[intent](query)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    query = " ".join(sys.argv[1:]) if len(sys.argv) > 1 else "搜索最近的 AI Agent 框架"
    print(f"查询: {query}\n")
    print(route(query))
