"""GitHub API 工具函数。

提供从 GitHub API 获取指定仓库基本信息的能力。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)

_GITHUB_API_BASE = "https://api.github.com"


@dataclass
class RepoInfo:
    """GitHub 仓库基本信息。"""

    full_name: str
    description: Optional[str]
    stars: int
    forks: int


def get_repo_info(
    owner: str,
    repo: str,
    token: Optional[str] = None,
    timeout: int = 10,
) -> RepoInfo:
    """从 GitHub API 获取指定仓库的基本信息。

    Args:
        owner: 仓库所有者（用户名或组织名）。
        repo: 仓库名称。
        token: 可选，GitHub 个人访问令牌，用于提升 API 速率限制。
        timeout: 请求超时时间（秒）。

    Returns:
        RepoInfo 对象，包含仓库全名、描述、Star 数与 Fork 数。

    Raises:
        ValueError: 仓库不存在或参数非法。
        RuntimeError: 网络异常或 API 请求失败。
    """
    url = f"{_GITHUB_API_BASE}/repos/{owner}/{repo}"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "ai-knowledge-base",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    request = Request(url, headers=headers)
    try:
        response = urlopen(request, timeout=timeout)
        payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        if exc.code == 404:
            raise ValueError(f"仓库不存在: {owner}/{repo}") from exc
        raise RuntimeError(f"GitHub API 返回错误状态码 {exc.code}") from exc
    except URLError as exc:
        raise RuntimeError(f"访问 GitHub API 失败: {exc.reason}") from exc

    return RepoInfo(
        full_name=payload.get("full_name"),
        description=payload.get("description"),
        stars=payload.get("stargazers_count", 0),
        forks=payload.get("forks_count", 0),
    )
