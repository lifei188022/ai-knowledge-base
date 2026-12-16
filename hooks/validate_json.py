#!/usr/bin/env python3
"""校验知识条目 JSON 文件是否符合标准结构。

支持单文件与多文件（含通配符 ``*.json``）输入。全部文件通过校验时以
状态码 0 退出；否则输出错误列表与汇总统计，并以状态码 1 退出。

用法::

    python hooks/validate_json.py <json_file> [json_file2 ...]
"""

import argparse
import glob
import json
import logging
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

logger = logging.getLogger("validate_json")

REQUIRED_FIELDS: dict[str, type] = {
    "id": str,
    "title": str,
    "source_url": str,
    "summary": str,
    "tags": list,
    "status": str,
}

VALID_STATUSES = frozenset({"draft", "review", "published", "archived"})
VALID_AUDIENCES = frozenset({"beginner", "intermediate", "advanced"})

ID_PATTERN = re.compile(
    r"^(?P<date>\d{8})-(?P<source>[a-zA-Z0-9_-]+)-(?P<seq>\d{3,})$"
)

MIN_SUMMARY_LENGTH = 20
MIN_TAGS = 1
MIN_SCORE = 1
MAX_SCORE = 10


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


def _is_valid_url(url: str) -> bool:
    """校验 URL 是否以 http/https 开头且带有效主机名。

    Args:
        url: 待校验的 URL。

    Returns:
        合法返回 True，否则返回 False。
    """
    parsed = urlparse(url)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _validate_id(value: str) -> str | None:
    """校验 ID 格式，返回错误信息或 None。

    期望格式为 ``<YYYYMMDD>-<source>-<NNN>``，如
    ``20260317-github-trending-001``。

    Args:
        value: ID 字符串。

    Returns:
        格式错误或日期无效时返回错误描述，否则返回 None。
    """
    match = ID_PATTERN.match(value)
    if match is None:
        return (
            "ID 格式错误: %s（期望 <YYYYMMDD>-<source>-<NNN>，"
            "如 20260317-github-trending-001）" % value
        )
    try:
        datetime.strptime(match.group("date"), "%Y%m%d")
    except ValueError:
        return "ID 日期无效: %s" % value
    return None


def validate_file(path: Path) -> list[str]:
    """校验单个 JSON 文件，返回错误信息列表。

    Args:
        path: JSON 文件路径。

    Returns:
        校验错误信息列表，为空表示通过。
    """
    errors: list[str] = []

    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return ["无法读取文件: %s" % exc]

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return ["JSON 解析失败: %s" % exc]

    if not isinstance(data, dict):
        return ["根节点必须是 JSON 对象（dict）"]

    for field, expected_type in REQUIRED_FIELDS.items():
        if field not in data:
            errors.append("缺少必填字段: %s" % field)
            continue
        value = data[field]
        if not isinstance(value, expected_type):
            errors.append(
                "字段类型错误: %s 期望 %s，实际 %s"
                % (field, expected_type.__name__, type(value).__name__)
            )

    if isinstance(data.get("id"), str):
        id_error = _validate_id(data["id"])
        if id_error:
            errors.append(id_error)

    status = data.get("status")
    if isinstance(status, str) and status not in VALID_STATUSES:
        errors.append(
            "status 非法: %s（允许值: %s）"
            % (status, ", ".join(sorted(VALID_STATUSES)))
        )

    source_url = data.get("source_url")
    if isinstance(source_url, str) and not _is_valid_url(source_url):
        errors.append("source_url 格式非法: %s" % source_url)

    summary = data.get("summary")
    if isinstance(summary, str) and len(summary) < MIN_SUMMARY_LENGTH:
        errors.append(
            "summary 过短: %d 字（最少 %d 字）"
            % (len(summary), MIN_SUMMARY_LENGTH)
        )

    tags = data.get("tags")
    if isinstance(tags, list):
        if len(tags) < MIN_TAGS:
            errors.append("tags 不能为空（至少 %d 个）" % MIN_TAGS)
        else:
            for index, tag in enumerate(tags):
                if not isinstance(tag, str):
                    errors.append("tags[%d] 类型错误: 期望 str" % index)

    if "score" in data:
        score = data["score"]
        if isinstance(score, bool) or not isinstance(score, (int, float)):
            errors.append("score 类型错误: 期望 number")
        elif not MIN_SCORE <= score <= MAX_SCORE:
            errors.append(
                "score 超出范围: %s（应为 %d-%d）"
                % (score, MIN_SCORE, MAX_SCORE)
            )

    audience = data.get("audience")
    if "audience" in data and audience not in VALID_AUDIENCES:
        errors.append(
            "audience 非法: %s（允许值: %s）"
            % (audience, ", ".join(sorted(VALID_AUDIENCES)))
        )

    return errors


def main(argv: list[str] | None = None) -> int:
    """命令行入口。

    Args:
        argv: 命令行参数，默认取 ``sys.argv[1:]``。

    Returns:
        校验通过返回 0，存在错误返回 1。
    """
    parser = argparse.ArgumentParser(
        description="校验知识条目 JSON 文件（支持通配符 *.json）"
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

    valid_count = 0
    invalid_paths: dict[Path, list[str]] = {}

    for path in paths:
        errors = validate_file(path)
        if errors:
            invalid_paths[path] = errors
        else:
            valid_count += 1

    for path, errors in invalid_paths.items():
        logger.error("%s: %d 个错误", path, len(errors))
        for error in errors:
            logger.error("  - %s", error)

    error_total = sum(len(errors) for errors in invalid_paths.values())
    logger.info(
        "汇总: 共 %d 个文件，通过 %d 个，失败 %d 个，错误 %d 条",
        len(paths),
        valid_count,
        len(invalid_paths),
        error_total,
    )

    return 1 if invalid_paths else 0


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s: %(message)s",
        stream=sys.stderr,
    )
    sys.exit(main())
