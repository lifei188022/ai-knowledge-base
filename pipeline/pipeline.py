#!/usr/bin/env python3
"""四步知识库自动化流水线。

采集（Collect）→ 分析（Analyze）→ 整理（Organize）→ 保存（Save）。

用法::

    python pipeline/pipeline.py --sources github,rss --limit 20
    python pipeline/pipeline.py --sources github --limit 5
    python pipeline/pipeline.py --sources rss --limit 10
    python pipeline/pipeline.py --sources github --limit 5 --provider deepseek
    python pipeline/pipeline.py --sources github --limit 5 --dry-run
    python pipeline/pipeline.py --verbose
"""

from __future__ import annotations

import argparse
import html
import json
import logging
import re
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import httpx

from model_client import Provider, chat, create_provider, tracker

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parents[1]
RAW_DIR = BASE_DIR / "knowledge" / "raw"
ARTICLES_DIR = BASE_DIR / "knowledge" / "articles"

GITHUB_SEARCH_URL = "https://api.github.com/search/repositories"
GITHUB_TOPICS = ["llm", "agent", "ai"]
USER_AGENT = "ai-knowledge-base-pipeline"
REQUEST_TIMEOUT = 30.0

RSS_FEEDS: dict[str, str] = {
    "hacker_news": "https://news.ycombinator.com/rss",
}

AI_FILTER_KEYWORDS = [
    "ai", "llm", "agent", "gpt", "openai", "anthropic", "gemini", "claude",
    "machine learning", "deep learning", "neural", "transformer", "diffusion",
    "model", "rag", "mcp", "chatbot", "copilot", "智能", "大模型", "模型",
]

VALID_STATUSES = frozenset({"draft", "review", "published", "archived"})
VALID_SOURCES = frozenset({"github", "rss"})
VALID_PROVIDERS = frozenset({"deepseek", "qwen", "openai"})

ITEM_RE = re.compile(r"<item>(.*?)</item>", re.DOTALL | re.IGNORECASE)
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.DOTALL | re.IGNORECASE)
LINK_RE = re.compile(r"<link[^>]*>(.*?)</link>", re.DOTALL | re.IGNORECASE)
DESC_RE = re.compile(
    r"<description[^>]*>(.*?)</description>", re.DOTALL | re.IGNORECASE
)
DATE_RE = re.compile(r"<pubDate[^>]*>(.*?)</pubDate>", re.DOTALL | re.IGNORECASE)


@dataclass
class RawItem:
    """采集到的原始内容。"""

    source: str
    title: str
    url: str
    summary: str
    stars: int | None = None
    language: str | None = None
    topics: list[str] = field(default_factory=list)
    published: str | None = None


@dataclass
class AnalyzedItem:
    """分析后的条目（原始信息 + LLM 分析结果）。"""

    source_key: str
    title: str
    url: str
    summary: str
    highlights: str
    relevance_score: int
    tags: list[str]
    stars: int | None = None
    language: str | None = None
    published: str | None = None


@dataclass
class Article:
    """标准知识条目。"""

    id: str
    title: str
    source: str
    source_url: str
    summary: str
    analysis: dict
    tags: list[str]
    status: str
    published_at: str

    def to_dict(self) -> dict:
        """序列化为标准 JSON 结构。"""
        return {
            "id": self.id,
            "title": self.title,
            "source": self.source,
            "source_url": self.source_url,
            "summary": self.summary,
            "analysis": self.analysis,
            "tags": self.tags,
            "status": self.status,
            "published_at": self.published_at,
        }


# ---- 工具函数 ----

def _utc_now_iso() -> str:
    """返回 UTC 时间的 ISO 8601 字符串（Z 后缀）。"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _article_source(source_key: str) -> str:
    """把采集源映射到知识条目的 source 字段。"""
    return "github_trending" if source_key == "github" else "hacker_news"


def _source_slug(source: str) -> str:
    """把条目的 source 字段映射为 ID 中的短横线形式。"""
    return "github-trending" if source == "github_trending" else "hacker-news"


def _filename_slug(title: str) -> str:
    """把标题转换为文件名 slug。"""
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return slug or "item"


def _read_json(path: Path) -> dict | None:
    """读取 JSON 文件，失败返回 None。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _parse_sources(value: str) -> list[str]:
    """解析 --sources 参数为去重后的采集源列表。"""
    result: list[str] = []
    for part in value.split(","):
        part = part.strip().lower()
        if part and part in VALID_SOURCES and part not in result:
            result.append(part)
    return result


# ---- Step 1: 采集 ----

def _collect_github(limit: int) -> list[RawItem]:
    """通过 GitHub Search API 按主题采集 AI 相关仓库（去重）。"""
    headers = {"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"}
    items: list[RawItem] = []
    seen: set[str] = set()

    with httpx.Client(timeout=REQUEST_TIMEOUT, headers=headers) as client:
        for topic in GITHUB_TOPICS:
            params = {
                "q": f"topic:{topic}",
                "sort": "stars",
                "order": "desc",
                "per_page": limit,
            }
            response = client.get(GITHUB_SEARCH_URL, params=params)
            response.raise_for_status()
            for repo in response.json().get("items", []):
                url = repo.get("html_url", "")
                if not url or url in seen:
                    continue
                seen.add(url)
                items.append(
                    RawItem(
                        source="github",
                        title=repo.get("full_name", ""),
                        url=url,
                        summary=repo.get("description") or "",
                        stars=repo.get("stargazers_count"),
                        language=repo.get("language"),
                        topics=list(repo.get("topics", [])),
                    )
                )
                if len(items) >= limit:
                    break
            if len(items) >= limit:
                break

    logger.info("GitHub 采集到 %d 条", len(items))
    return items


def _strip_html(text: str) -> str:
    """去除 CDATA 与 HTML 标签并反转义。"""
    text = re.sub(r"<!\[CDATA\[|\]\]>", "", text)
    text = re.sub(r"<[^>]+>", "", text)
    return html.unescape(text).strip()


def _first_match(pattern: re.Pattern, text: str) -> str:
    """返回正则首次匹配的组，无匹配返回空串。"""
    match = pattern.search(text)
    return match.group(1).strip() if match else ""


def _parse_rss(text: str) -> list[tuple[str, str, str, str]]:
    """用简易正则解析 RSS，返回 (title, link, description, pubDate) 列表。"""
    results: list[tuple[str, str, str, str]] = []
    for block in ITEM_RE.findall(text):
        title = _strip_html(_first_match(TITLE_RE, block))
        link = _first_match(LINK_RE, block)
        description = _strip_html(_first_match(DESC_RE, block))
        pub_date = _first_match(DATE_RE, block)
        if title and link:
            results.append((title, link, description, pub_date))
    return results


def _is_ai_related(title: str, description: str) -> bool:
    """判断 RSS 条目是否与 AI 相关。"""
    text = f"{title} {description}".lower()
    return any(keyword in text for keyword in AI_FILTER_KEYWORDS)


def _collect_rss(limit: int) -> list[RawItem]:
    """从 RSS 源采集并过滤 AI 相关内容。"""
    items: list[RawItem] = []
    with httpx.Client(
        timeout=REQUEST_TIMEOUT, follow_redirects=True
    ) as client:
        for feed_name, feed_url in RSS_FEEDS.items():
            try:
                response = client.get(feed_url)
                response.raise_for_status()
            except httpx.HTTPError as exc:
                logger.warning("RSS 源 %s 获取失败: %s", feed_name, exc)
                continue
            for title, link, description, pub_date in _parse_rss(response.text):
                if not _is_ai_related(title, description):
                    continue
                items.append(
                    RawItem(
                        source="rss",
                        title=title,
                        url=link,
                        summary=description,
                        published=pub_date,
                    )
                )
    items = items[:limit]
    logger.info("RSS 采集到 %d 条", len(items))
    return items


def _save_raw(items: list[RawItem]) -> None:
    """将原始采集数据按源分组写入 knowledge/raw/。"""
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    grouped: dict[str, list[RawItem]] = {}
    for item in items:
        grouped.setdefault(item.source, []).append(item)
    for source_key, group in grouped.items():
        payload = {
            "source": _article_source(source_key),
            "collected_at": _utc_now_iso(),
            "items": [asdict(item) for item in group],
        }
        path = RAW_DIR / f"{source_key}-{date_str}.json"
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        logger.info("已保存原始数据: %s（%d 条）", path, len(group))


def step_collect(sources: list[str], limit: int, dry_run: bool) -> list[RawItem]:
    """Step 1：采集。按源调用采集器并保存原始数据。

    Args:
        sources: 采集源列表（github / rss）。
        limit: 每个源采集条数上限。
        dry_run: 干跑模式，跳过写入。

    Returns:
        采集到的原始条目列表。
    """
    items: list[RawItem] = []
    if "github" in sources:
        try:
            items.extend(_collect_github(limit))
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            logger.warning("GitHub 采集失败: %s", exc)
    if "rss" in sources:
        try:
            items.extend(_collect_rss(limit))
        except httpx.HTTPError as exc:
            logger.warning("RSS 采集失败: %s", exc)

    logger.info("Step 1 采集完成，共 %d 条", len(items))
    if not dry_run:
        _save_raw(items)
    return items


# ---- Step 2: 分析 ----

def _build_prompt(item: RawItem) -> str:
    """构造发给 LLM 的分析提示词。"""
    topics = ", ".join(item.topics) if item.topics else "无"
    return (
        "你是 AI 技术内容分析助手。请对以下内容生成中文分析，"
        "严格输出 JSON（不要 markdown 代码块），字段如下：\n"
        '{"summary": "不超过 50 字的中文摘要", '
        '"highlights": "技术亮点（基于事实）", '
        '"relevance_score": 8, "tags": ["llm", "agent"]}\n\n'
        f"标题: {item.title}\n"
        f"描述: {item.summary}\n"
        f"标签: {topics}\n"
    )


def _parse_analysis(text: str) -> dict:
    """解析 LLM 返回的分析 JSON。"""
    cleaned = re.sub(r"```(?:json)?", "", text).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if match:
            return json.loads(match.group())
        raise


def _coerce_score(value: object) -> int:
    """把评分规约到 1-10 的整数。"""
    if isinstance(value, bool):
        return 5
    if isinstance(value, (int, float)):
        return max(1, min(10, int(value)))
    return 5


def _coerce_tags(value: object) -> list[str]:
    """把标签规约为字符串列表。"""
    if not isinstance(value, list):
        return ["llm"]
    tags = [t for t in value if isinstance(t, str)]
    return tags if tags else ["llm"]


def _mock_summary(item: RawItem) -> str:
    """干跑模式下生成占位摘要（保证达到最低字数）。"""
    parts = [
        part.strip() for part in (item.title, item.summary) if part and part.strip()
    ]
    summary = "：".join(parts)
    return summary or "AI 相关技术内容（干跑占位摘要）"


def _analyze_item(
    item: RawItem, provider: Provider | None, dry_run: bool
) -> AnalyzedItem:
    """分析单条内容；干跑模式使用占位结果。"""
    if dry_run:
        summary = _mock_summary(item)
        highlights = item.summary or item.title
        score = 5
        tags = item.topics[:3] if item.topics else ["llm"]
    else:
        prompt = _build_prompt(item)
        response = chat(prompt, provider=provider)
        result = _parse_analysis(response["content"])
        summary = result.get("summary", item.summary or item.title)
        highlights = result.get("highlights", "")
        score = _coerce_score(result.get("relevance_score"))
        tags = _coerce_tags(result.get("tags"))

    return AnalyzedItem(
        source_key=item.source,
        title=item.title,
        url=item.url,
        summary=str(summary),
        highlights=str(highlights),
        relevance_score=score,
        tags=tags,
        stars=item.stars,
        language=item.language,
        published=item.published,
    )


def step_analyze(
    items: list[RawItem], dry_run: bool, provider: str | None = None
) -> tuple[list[AnalyzedItem], str | None]:
    """Step 2：分析。调用 LLM 生成摘要、评分与标签。

    Args:
        items: 采集到的原始条目列表。
        dry_run: 干跑模式，跳过真实 LLM 调用。
        provider: provider 名称（deepseek/qwen/openai），缺省时自动推断。

    Returns:
        ``(分析后的条目列表, provider 名称)``；干跑模式下 provider 名称为
        None。

    Raises:
        ValueError: 非干跑模式且缺少 API Key 或 provider 非法。
    """
    provider_obj = None if dry_run else create_provider(provider=provider)
    analyzed = [_analyze_item(item, provider_obj, dry_run) for item in items]
    logger.info("Step 2 分析完成，共 %d 条", len(analyzed))
    return analyzed, None if provider_obj is None else provider_obj.name


# ---- Step 3: 整理 ----

def _load_existing_urls(articles_dir: Path) -> set[str]:
    """读取已有知识条目的 source_url 用于去重。"""
    urls: set[str] = set()
    if not articles_dir.exists():
        return urls
    for path in articles_dir.glob("*.json"):
        data = _read_json(path)
        if data and isinstance(data.get("source_url"), str):
            urls.add(data["source_url"])
    return urls


def _next_seq(articles_dir: Path, date_str: str, source_slug: str) -> int:
    """计算给定日期与来源的下一个可用序号。"""
    max_seq = 0
    for path in articles_dir.glob(f"{date_str}-{source_slug}-*.json"):
        data = _read_json(path)
        if data and isinstance(data.get("id"), str):
            match = re.search(r"-(\d+)$", data["id"])
            if match:
                max_seq = max(max_seq, int(match.group(1)))
    return max_seq + 1


def _to_article(entry: AnalyzedItem, now: datetime) -> Article:
    """把分析结果格式化为标准知识条目。"""
    return Article(
        id="",
        title=entry.title,
        source=_article_source(entry.source_key),
        source_url=entry.url,
        summary=entry.summary,
        analysis={
            "highlights": entry.highlights,
            "relevance_score": entry.relevance_score,
        },
        tags=entry.tags,
        status="published",
        published_at=entry.published or _utc_now_iso(),
    )


def _validate_article(article: Article) -> list[str]:
    """校验条目，返回错误列表。"""
    errors: list[str] = []
    if not article.title:
        errors.append("title 为空")
    if not article.source_url.startswith(("http://", "https://")):
        errors.append("source_url 非法")
    if len(article.summary) < 20:
        errors.append("summary 过短")
    if not article.tags:
        errors.append("tags 为空")
    if article.status not in VALID_STATUSES:
        errors.append("status 非法")
    score = article.analysis.get("relevance_score")
    if not isinstance(score, int) or not 1 <= score <= 10:
        errors.append("relevance_score 越界")
    return errors


def _assign_ids(
    articles: list[Article], articles_dir: Path, date_str: str
) -> None:
    """按来源为文章分配全局唯一 ID。"""
    counters: dict[str, int] = {}
    for article in articles:
        slug = _source_slug(article.source)
        if slug not in counters:
            counters[slug] = _next_seq(articles_dir, date_str, slug)
        article.id = f"{date_str}-{slug}-{counters[slug]:04d}"
        counters[slug] += 1


def step_organize(
    analyzed: list[AnalyzedItem], articles_dir: Path, now: datetime
) -> tuple[list[Article], int]:
    """Step 3：整理。去重、标准化与校验。

    Args:
        analyzed: 分析后的条目列表。
        articles_dir: 知识条目目录。
        now: 当前时间。

    Returns:
        合法文章列表与跳过的条目数。
    """
    existing_urls = _load_existing_urls(articles_dir)
    date_str = now.strftime("%Y%m%d")

    articles: list[Article] = []
    skipped = 0
    seen: set[str] = set()
    for entry in analyzed:
        if not entry.url or entry.url in existing_urls or entry.url in seen:
            skipped += 1
            logger.debug("跳过重复: %s", entry.url)
            continue
        seen.add(entry.url)
        article = _to_article(entry, now)
        errors = _validate_article(article)
        if errors:
            skipped += 1
            logger.warning(
                "跳过非法条目 %s: %s", entry.url, "; ".join(errors)
            )
            continue
        articles.append(article)

    _assign_ids(articles, articles_dir, date_str)
    logger.info("Step 3 整理完成，有效 %d 条，跳过 %d 条", len(articles), skipped)
    return articles, skipped


# ---- Step 4: 保存 ----

def step_save(
    articles: list[Article], articles_dir: Path, dry_run: bool
) -> list[Path]:
    """Step 4：保存。将文章写入独立 JSON 文件。

    Args:
        articles: 标准知识条目列表。
        articles_dir: 知识条目目录。
        dry_run: 干跑模式，跳过写入。

    Returns:
        实际（或将会）写入的文件路径列表。
    """
    articles_dir.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    for article in articles:
        prefix = "-".join(article.id.split("-")[:-1])
        path = articles_dir / f"{prefix}-{_filename_slug(article.title)}.json"
        if dry_run:
            logger.info("[dry-run] 将保存: %s", path)
        else:
            path.write_text(
                json.dumps(article.to_dict(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            logger.info("已保存: %s", path)
        saved.append(path)
    return saved


# ---- 流水线编排 ----

def run_pipeline(
    sources: list[str],
    limit: int,
    dry_run: bool,
    provider: str | None = None,
) -> dict[str, int]:
    """执行四步流水线。

    Args:
        sources: 采集源列表。
        limit: 每个源采集条数上限。
        dry_run: 干跑模式。
        provider: provider 名称（deepseek/qwen/openai），缺省时自动推断。

    Returns:
        各步骤统计信息。
    """
    now = datetime.now(timezone.utc)
    raw_items = step_collect(sources, limit, dry_run)
    analyzed, provider_name = step_analyze(raw_items, dry_run, provider)
    articles, skipped = step_organize(analyzed, ARTICLES_DIR, now)
    saved_paths = step_save(articles, ARTICLES_DIR, dry_run)
    if not dry_run:
        tracker.report(provider_name)
    return {
        "collected": len(raw_items),
        "analyzed": len(analyzed),
        "organized": len(articles),
        "saved": len(saved_paths),
        "skipped": skipped,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(
        description="四步知识库自动化流水线（采集→分析→整理→保存）"
    )
    parser.add_argument(
        "--sources",
        default="github,rss",
        help="采集源，逗号分隔：github,rss（默认 github,rss）",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=20,
        help="每个源采集条数上限（默认 20）",
    )
    parser.add_argument(
        "--provider",
        default=None,
        help="LLM provider：deepseek/qwen/openai（默认自动推断）",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="干跑模式：不写文件、不调用真实 LLM",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="输出 DEBUG 级别日志",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """命令行入口。

    Args:
        argv: 命令行参数，默认取 ``sys.argv[1:]``。

    Returns:
        0 成功，1 执行失败，2 参数错误。
    """
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    sources = _parse_sources(args.sources)
    if not sources:
        logger.error("无效的 --sources: %s（可选值 github,rss）", args.sources)
        return 2
    if args.limit < 1:
        logger.error("--limit 必须 >= 1")
        return 2

    provider = (args.provider or "").strip().lower() or None
    if provider is not None and provider not in VALID_PROVIDERS:
        logger.error(
            "无效的 --provider: %s（可选值 deepseek,qwen,openai）", args.provider
        )
        return 2

    try:
        stats = run_pipeline(sources, args.limit, args.dry_run, provider)
    except (httpx.HTTPError, ValueError, RuntimeError) as exc:
        logger.error("流水线执行失败: %s", exc)
        return 1

    logger.info(
        "完成: 采集 %(collected)d，分析 %(analyzed)d，整理 %(organized)d，"
        "保存 %(saved)d，跳过 %(skipped)d",
        stats,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
