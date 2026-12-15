"""GitHub API 工具函数。

提供从 GitHub REST API 获取仓库基本信息的能力。
仅使用标准库，避免额外依赖。
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from dataclasses import dataclass

logger = logging.getLogger(__name__)

GITHUB_API_BASE = "https://api.github.com/repos"
REQUEST_TIMEOUT = 15


@dataclass
class RepoInfo:
    """仓库基本信息。"""

    stars: int
    forks: int
    description: str | None


def get_repo_info(
    owner: str,
    repo: str,
    token: str | None = None,
) -> RepoInfo:
    """获取指定仓库的 Star 数、Fork 数与描述。

    Args:
        owner: 仓库所有者（用户名或组织名）。
        repo: 仓库名。
        token: 可选的 GitHub Personal Access Token，用于提高 API 速率上限。

    Returns:
        RepoInfo: 包含 stars、forks 与 description 的数据对象。

    Raises:
        ValueError: 仓库不存在（HTTP 404）或参数非法。
        RuntimeError: 网络错误、限流或其他 API 异常。
    """
    url = f"{GITHUB_API_BASE}/{owner}/{repo}"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "ai-knowledge-base",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    request = urllib.request.Request(url, headers=headers)

    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise ValueError(f"仓库不存在: {owner}/{repo}") from exc
        raise RuntimeError(
            f"GitHub API 请求失败 (HTTP {exc.code}): {owner}/{repo}"
        ) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"网络错误: {exc.reason}") from exc

    logger.info("已获取仓库信息: %s/%s", owner, repo)
    return RepoInfo(
        stars=payload.get("stargazers_count", 0),
        forks=payload.get("forks_count", 0),
        description=payload.get("description"),
    )
