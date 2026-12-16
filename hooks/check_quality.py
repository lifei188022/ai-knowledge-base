#!/usr/bin/env python3
"""对知识条目 JSON 文件做 5 维度质量评分。

支持单文件与多文件（含通配符 ``*.json``）输入。按摘要质量、技术深度、
格式规范、标签精度、空洞词检测五个维度打分（加权总分 100），输出可视化
进度条、各维度得分与等级（A/B/C）。存在 C 级文件时以状态码 1 退出。

用法::

    python hooks/check_quality.py <json_file> [json_file2 ...]
"""

import argparse
import glob
import json
import logging
import re
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

logger = logging.getLogger("check_quality")

# ---- 常量定义 ----

VALID_STATUSES = frozenset({"draft", "review", "published", "archived"})

STANDARD_TAGS = frozenset({
    "ai", "llm", "agent", "mcp", "rag", "gpt", "sdk", "api",
    "ai-agent", "multi-agent", "agent-framework", "autonomous-agents",
    "self-improving-agent", "agent-skill", "agent-skills",
    "computer-use", "gui-agent", "voice-agent", "desktop-agent",
    "voice-control", "local-llm", "local-ai",
    "prompt-engineering", "prompt-injection", "llm-evaluation",
    "agentic-coding", "llm-agents", "llm-security",
    "ai-security", "vulnerability-research", "rce", "reverse-engineering",
    "mcp-server", "subagent", "subagents",
    "ai-coding", "ai-coworker", "ai-agents",
    "image-generation", "multimodal", "vision-language-model",
    "gamedev", "pixel-art", "chatbot",
    "gemini", "vertex-ai", "antigravity", "claude",
    "android", "mobile", "macos", "rust", "python",
    "self-hosted", "open-source", "orchestration", "governance",
    "gguf", "bim", "revit",
    "opencode-plugin", "prompt-armor",
    "embedding", "vector", "fine-tuning", "inference",
})

TECH_KEYWORDS_ZH = frozenset({
    "模型", "智能体", "大模型", "推理", "训练", "微调", "多模态",
    "向量", "嵌入", "神经网络", "深度学习", "语音", "图像", "开源",
    "框架", "部署", "多智能体", "计算机视觉", "自然语言",
})

TECH_KEYWORDS_EN = frozenset({
    "llm", "agent", "ai", "mcp", "rag", "gpt", "sdk", "api",
    "transformer", "computer-use", "fine-tuning", "inference",
})

EMPTY_WORDS_ZH = frozenset({
    "赋能", "抓手", "闭环", "打通", "全链路", "底层逻辑",
    "颗粒度", "对齐", "拉通", "沉淀", "强大的", "革命性的",
})

EMPTY_WORDS_EN = frozenset({
    "groundbreaking", "revolutionary", "game-changing", "cutting-edge",
    "state-of-the-art", "best-in-class", "world-class", "next-generation",
    "bleeding-edge",
})

MAX_SUMMARY = 25
MAX_TECH = 25
MAX_FORMAT = 20
MAX_TAGS = 15
MAX_EMPTY = 15

GRADE_A = 80
GRADE_B = 60


@dataclass
class DimensionScore:
    """单个评分维度的得分。

    Attributes:
        name: 维度名称。
        score: 该维度实际得分。
        max_score: 该维度满分。
        detail: 得分说明。
    """

    name: str
    score: float
    max_score: int
    detail: str = ""


@dataclass
class QualityReport:
    """单个文件的质量评分报告。

    Attributes:
        path: 文件路径。
        dimensions: 各维度得分列表，解析失败时为空。
        error: 解析错误信息，无错误时为 None。
    """

    path: Path
    dimensions: list[DimensionScore]
    error: str | None = None

    @property
    def total(self) -> float:
        """加权总分（满分 100）。"""
        if not self.dimensions:
            return 0.0
        return round(sum(dim.score for dim in self.dimensions), 1)

    @property
    def grade(self) -> str:
        """等级：A >= 80，B >= 60，其余为 C。"""
        if self.total >= GRADE_A:
            return "A"
        if self.total >= GRADE_B:
            return "B"
        return "C"


def expand_paths(patterns: list[str]) -> list[Path]:
    """将文件路径与通配符模式展开为去重后的路径列表。

    Args:
        patterns: 命令行传入的文件路径或通配符模式。

    Returns:
        去重后的 :class:`Path` 列表；未匹配任何文件的模式按字面路径返回。
    """
    seen: dict[str, Path] = {}
    for pattern in patterns:
        matches = glob.glob(pattern)
        if matches:
            for match in sorted(matches):
                seen[match] = Path(match)
        else:
            seen[pattern] = Path(pattern)
    return list(seen.values())


def _is_valid_url(value: object) -> bool:
    """校验 URL 是否以 http/https 开头且带有效主机名。"""
    if not isinstance(value, str):
        return False
    parsed = urlparse(value)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _is_valid_timestamp(value: object) -> bool:
    """校验 ISO 8601 时间戳是否可解析。"""
    if not isinstance(value, str) or not value:
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


def _get_score_field(data: dict) -> int | None:
    """从条目中取 1-10 的相关性评分，兼容 analysis.relevance_score 与 score。"""
    analysis = data.get("analysis")
    if isinstance(analysis, dict):
        value = analysis.get("relevance_score")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return int(value)
    value = data.get("score")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value)
    return None


def _keyword_hits(text: str) -> int:
    """统计摘要命中的技术关键词数量。"""
    hits = 0
    lowered = text.lower()
    for word in TECH_KEYWORDS_ZH:
        if word in text:
            hits += 1
    for word in TECH_KEYWORDS_EN:
        if re.search(r"\b%s\b" % re.escape(word), lowered):
            hits += 1
    return hits


def _find_empty_words(text: str) -> list[str]:
    """返回文本中命中的空洞词列表。"""
    found: list[str] = []
    lowered = text.lower()
    for word in EMPTY_WORDS_ZH:
        if word in text:
            found.append(word)
    for word in EMPTY_WORDS_EN:
        if word in lowered:
            found.append(word)
    return found


def _score_summary(summary: str) -> DimensionScore:
    """摘要质量维度（满分 25）。"""
    length = len(summary)
    if length >= 50:
        score = float(MAX_SUMMARY)
        detail = "长度 %d 字，达满分线" % length
    elif length >= 20:
        score = 20.0
        detail = "长度 %d 字，达基本分" % length
    else:
        score = 10.0
        detail = "长度 %d 字，低于 20 字基本线" % length

    hits = _keyword_hits(summary)
    if hits:
        if score < MAX_SUMMARY:
            bonus = min(hits, 3)
            score = min(score + bonus, float(MAX_SUMMARY))
            detail += "；命中 %d 个技术关键词，奖励 +%d" % (hits, bonus)
        else:
            detail += "；命中 %d 个技术关键词" % hits
    return DimensionScore("摘要质量", score, MAX_SUMMARY, detail)


def _score_tech(data: dict) -> DimensionScore:
    """技术深度维度（满分 25），由 score 字段 1-10 映射到 0-25。"""
    score = _get_score_field(data)
    if score is None:
        return DimensionScore("技术深度", 0.0, MAX_TECH, "缺少 score 字段")
    if not 1 <= score <= 10:
        return DimensionScore(
            "技术深度", 0.0, MAX_TECH, "score 超出范围: %d" % score
        )
    value = round((score - 1) * MAX_TECH / 9, 1)
    return DimensionScore(
        "技术深度", value, MAX_TECH, "score=%d 映射为 %.1f" % (score, value)
    )


def _score_format(data: dict) -> DimensionScore:
    """格式规范维度（满分 20），id/title/source_url/status/时间戳各 4 分。"""
    def non_empty(value: object) -> bool:
        return isinstance(value, str) and bool(value.strip())

    checks: list[tuple[str, bool]] = [
        ("id", non_empty(data.get("id"))),
        ("title", non_empty(data.get("title"))),
        ("source_url", _is_valid_url(data.get("source_url"))),
        ("status", data.get("status") in VALID_STATUSES),
        ("时间戳", _is_valid_timestamp(data.get("published_at"))),
    ]
    score = sum(4 for _, ok in checks if ok)
    failed = [name for name, ok in checks if not ok]
    detail = "缺失/非法: " + ", ".join(failed) if failed else "五项齐全"
    return DimensionScore("格式规范", float(score), MAX_FORMAT, detail)


def _score_tags(tags: list) -> DimensionScore:
    """标签精度维度（满分 15），1-3 个合法标签最佳。"""
    if not isinstance(tags, list) or not tags:
        return DimensionScore("标签精度", 0.0, MAX_TAGS, "无标签")

    invalid = [t for t in tags if not isinstance(t, str) or t not in STANDARD_TAGS]
    score = float(MAX_TAGS) - len(invalid) * 5
    if len(tags) > 3:
        score -= (len(tags) - 3) * 3
    score = max(score, 0.0)

    if not invalid and 1 <= len(tags) <= 3:
        detail = "%d 个标签，全部合法" % len(tags)
    else:
        parts: list[str] = []
        if invalid:
            parts.append("%d 个非法标签(%s)" % (len(invalid), ", ".join(invalid)))
        if len(tags) > 3:
            parts.append("标签数 %d 超过 3" % len(tags))
        detail = "; ".join(parts) or "标签不理想"
    return DimensionScore("标签精度", score, MAX_TAGS, detail)


def _score_empty_words(text: str) -> DimensionScore:
    """空洞词检测维度（满分 15），命中空洞词逐项扣分。"""
    found = _find_empty_words(text)
    score = max(float(MAX_EMPTY) - len(found) * 3, 0.0)
    detail = "命中空洞词: " + ", ".join(found) if found else "无空洞词"
    return DimensionScore("空洞词检测", score, MAX_EMPTY, detail)


def score_file(path: Path) -> QualityReport:
    """对单个 JSON 文件做 5 维度评分。

    Args:
        path: JSON 文件路径。

    Returns:
        质量评分报告。
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return QualityReport(path, [], error="无法读取文件: %s" % exc)

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return QualityReport(path, [], error="JSON 解析失败: %s" % exc)

    if not isinstance(data, dict):
        return QualityReport(path, [], error="根节点必须是 JSON 对象（dict）")

    summary = data.get("summary", "")
    if not isinstance(summary, str):
        summary = ""

    highlights = ""
    analysis = data.get("analysis")
    if isinstance(analysis, dict) and isinstance(analysis.get("highlights"), str):
        highlights = analysis["highlights"]

    empty_text = "%s %s" % (summary, highlights)

    dimensions = [
        _score_summary(summary),
        _score_tech(data),
        _score_format(data),
        _score_tags(data.get("tags", [])),
        _score_empty_words(empty_text),
    ]
    return QualityReport(path, dimensions)


def _draw_progress(done: int, total: int, width: int = 30) -> None:
    """在 stderr 上绘制单行 ASCII 进度条。"""
    filled = int(width * done / total) if total else width
    bar = "#" * filled + "-" * (width - filled)
    sys.stderr.write("\r[%s] %d/%d" % (bar, done, total))
    sys.stderr.flush()


def main(argv: list[str] | None = None) -> int:
    """命令行入口。

    Args:
        argv: 命令行参数，默认取 ``sys.argv[1:]``。

    Returns:
        无 C 级文件返回 0，存在 C 级文件返回 1。
    """
    parser = argparse.ArgumentParser(
        description="对知识条目 JSON 文件做 5 维度质量评分（支持通配符 *.json）"
    )
    parser.add_argument(
        "files",
        nargs="+",
        help="一个或多个 JSON 文件或通配符模式",
    )
    args = parser.parse_args(argv)

    paths = expand_paths(args.files)
    if not paths:
        logger.error("未找到任何匹配的 JSON 文件")
        return 1

    use_progress = sys.stderr.isatty()
    total = len(paths)
    reports: list[QualityReport] = []
    for index, path in enumerate(paths, 1):
        reports.append(score_file(path))
        if use_progress:
            _draw_progress(index, total)
    if use_progress:
        sys.stderr.write("\n")

    grade_counts: Counter = Counter()
    for report in reports:
        grade_counts[report.grade] += 1
        if report.error:
            logger.info("%s: %s → C", report.path, report.error)
            continue
        logger.info("%s: %s (%.1f/100)", report.path, report.grade, report.total)
        for dim in report.dimensions:
            logger.info(
                "    %s: %.1f/%d  %s",
                dim.name,
                dim.score,
                dim.max_score,
                dim.detail,
            )

    logger.info(
        "汇总: 共 %d 个文件，A %d，B %d，C %d",
        len(reports),
        grade_counts.get("A", 0),
        grade_counts.get("B", 0),
        grade_counts.get("C", 0),
    )

    return 1 if grade_counts.get("C", 0) > 0 else 0


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(message)s",
        stream=sys.stdout,
    )
    sys.exit(main())
