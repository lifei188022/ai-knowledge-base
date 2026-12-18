#!/usr/bin/env python3
"""本地知识库 MCP Server。

通过 JSON-RPC 2.0 over stdio 暴露知识库检索能力，供支持 MCP 的 AI 工具调用。

用法::

    python mcp_knowledge_server.py

仅依赖 Python 标准库。日志输出到 stderr，避免污染 stdio 协议通道。
"""

from __future__ import annotations

import json
import logging
import sys
from collections import Counter
from pathlib import Path

logger = logging.getLogger(__name__)
logging.basicConfig(
    stream=sys.stderr,
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)

BASE_DIR = Path(__file__).resolve().parent
ARTICLES_DIR = BASE_DIR / "knowledge" / "articles"

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "knowledge-base"
SERVER_VERSION = "1.0.0"

TOOLS = [
    {
        "name": "search_articles",
        "description": "按关键词搜索知识库文章，匹配标题与摘要，返回相关条目列表。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "keyword": {
                    "type": "string",
                    "description": "搜索关键词，匹配标题与摘要。",
                },
                "limit": {
                    "type": "integer",
                    "description": "返回结果数量上限，默认 5。",
                    "default": 5,
                },
            },
            "required": ["keyword"],
        },
    },
    {
        "name": "get_article",
        "description": "按文章 ID 获取完整内容。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "article_id": {
                    "type": "string",
                    "description": "文章唯一标识 ID。",
                },
            },
            "required": ["article_id"],
        },
    },
    {
        "name": "knowledge_stats",
        "description": "返回知识库统计信息：文章总数、来源分布、热门标签。",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
]


def _article_score(article: dict) -> int:
    """提取文章评分，兼容 analysis.relevance_score 与顶层 score 两种字段。"""
    analysis = article.get("analysis")
    if isinstance(analysis, dict) and isinstance(analysis.get("relevance_score"), int):
        return analysis["relevance_score"]
    if isinstance(article.get("score"), int):
        return article["score"]
    return 0


def load_articles() -> list[dict]:
    """读取 knowledge/articles/ 下所有 JSON 文件，返回文章列表。

    Returns:
        解析成功的文章字典列表，顺序为文件名排序；解析失败的文件记录日志并跳过。
    """
    articles: list[dict] = []
    for path in sorted(ARTICLES_DIR.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            logger.warning("跳过无效文章文件 %s: %s", path.name, exc)
            continue
        if isinstance(data, dict):
            articles.append(data)
    return articles


def search_articles(keyword: str, limit: int = 5) -> list[dict]:
    """按关键词搜索文章标题与摘要，按评分降序返回。

    Args:
        keyword: 搜索关键词，大小写不敏感。
        limit: 返回数量上限。

    Returns:
        匹配文章的摘要列表，每项包含 id/title/source/summary/tags/score。
    """
    keyword = keyword.strip().lower()
    if not keyword:
        return []

    results: list[dict] = []
    for article in load_articles():
        haystack = " ".join(
            str(article.get(field, ""))
            for field in ("title", "summary")
        ).lower()
        if keyword in haystack:
            results.append(article)

    results.sort(key=_article_score, reverse=True)
    results = results[: max(1, int(limit))]

    return [
        {
            "id": article.get("id"),
            "title": article.get("title"),
            "source": article.get("source"),
            "summary": article.get("summary"),
            "tags": article.get("tags", []),
            "score": _article_score(article),
        }
        for article in results
    ]


def get_article(article_id: str) -> dict | None:
    """按 ID 返回文章完整内容。

    Args:
        article_id: 文章唯一标识 ID。

    Returns:
        文章完整字典；未找到时返回 None。
    """
    for article in load_articles():
        if article.get("id") == article_id:
            return article
    return None


def knowledge_stats() -> dict:
    """统计知识库：文章总数、来源分布、热门标签。

    Returns:
        包含 total / sources / top_tags 的统计字典。
    """
    articles = load_articles()
    sources = Counter(article.get("source", "unknown") for article in articles)
    tags = Counter(
        tag for article in articles for tag in article.get("tags", [])
    )
    return {
        "total": len(articles),
        "sources": dict(sources.most_common()),
        "top_tags": [
            {"tag": tag, "count": count}
            for tag, count in tags.most_common(10)
        ],
    }


def _tool_result(text: str, is_error: bool = False) -> dict:
    """构造 MCP tools/call 的 content 结果。"""
    return {
        "content": [{"type": "text", "text": text}],
        "isError": is_error,
    }


def _call_tool(name: str, arguments: dict) -> dict:
    """分发并执行具体工具。"""
    if name == "search_articles":
        keyword = str(arguments.get("keyword", ""))
        limit = arguments.get("limit", 5)
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            limit = 5
        result = search_articles(keyword, limit)
        return _tool_result(
            json.dumps(result, ensure_ascii=False, indent=2)
        )

    if name == "get_article":
        article_id = str(arguments.get("article_id", ""))
        article = get_article(article_id)
        if article is None:
            return _tool_result(
                f"未找到文章: {article_id}", is_error=True
            )
        return _tool_result(json.dumps(article, ensure_ascii=False, indent=2))

    if name == "knowledge_stats":
        stats = knowledge_stats()
        return _tool_result(
            json.dumps(stats, ensure_ascii=False, indent=2)
        )

    return _tool_result(f"未知工具: {name}", is_error=True)


def _handle_request(request: dict) -> dict | None:
    """处理单个 JSON-RPC 请求，返回响应；通知类消息返回 None。"""
    method = request.get("method")
    request_id = request.get("id")
    params = request.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        }

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {"tools": TOOLS},
        }

    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": _call_tool(name, arguments),
        }

    if method in ("notifications/initialized", "notifications/cancelled"):
        return None

    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": -32601, "message": f"方法未找到: {method}"},
    }


def _write(response: dict) -> None:
    """将响应写入 stdout 并立即刷新。"""
    sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> None:
    """主循环：逐行读取 stdin 上的 JSON-RPC 消息并处理。"""
    logger.info(
        "知识库 MCP Server 启动，文章目录: %s，共 %d 篇",
        ARTICLES_DIR,
        len(load_articles()),
    )
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError as exc:
            logger.warning("无效 JSON 输入: %s", exc)
            continue
        try:
            response = _handle_request(request)
        except Exception as exc:  # noqa: BLE001 - 兜底异常，避免服务中断
            logger.exception("处理请求失败: %s", exc)
            response = {
                "jsonrpc": "2.0",
                "id": request.get("id"),
                "error": {"code": -32603, "message": f"内部错误: {exc}"},
            }
        if response is not None:
            _write(response)


if __name__ == "__main__":
    main()
