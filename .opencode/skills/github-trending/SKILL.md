---
name: github-trending
description: 当需要采集 GitHub 热门开源项目时使用此技能
allowed-tools: Read, Grep, Glob, WebFetch
---

# GitHub Trending 采集技能

## 使用场景

当需要从 GitHub 采集热门开源项目，特别是 AI/LLM/Agent 领域的技术动态时使用本技能。适用于日常趋势跟踪、知识库内容补充等场景。

## 执行步骤

1. **搜索热门仓库**：调用 GitHub Search API，按 stars 排序搜索近期热门仓库（`https://api.github.com/search/repositories?q=...&sort=stars`）。
2. **提取信息**：从搜索结果中提取每个仓库的 name、url、stars、language、topics 等字段。
3. **过滤**：纳入 AI/LLM/Agent 相关项目，排除 Awesome 列表等聚合类仓库。
4. **去重**：依据 `source_url`（仓库 URL）去重，避免重复采集已存在的内容。
5. **撰写中文摘要**：按公式「项目名 + 做什么 + 为什么值得关注」为每个项目生成中文摘要。
6. **排序取 Top 15**：按 stars 降序排序，取前 15 个仓库。
7. **输出 JSON**：将结果写入 `knowledge/raw/github-trending-YYYY-MM-DD.json`。

## 注意事项

- 禁止修改或删除 `knowledge/raw/` 中已有的原始采集数据。
- 禁止裸 `print()`，统一使用 `logging` 输出日志。
- 遵循 PEP 8，行宽不超过 88 字符，命名使用 `snake_case`。
- 禁止在未去重的情况下重复采集同一 `source_url` 的内容。
- 禁止提交任何 API Key、Token 等敏感凭证。

## 输出格式

输出 JSON 文件保存到 `knowledge/raw/github-trending-YYYY-MM-DD.json`，结构如下：

```json
{
  "source": "github_trending",
  "skill": "github-trending",
  "collected_at": "2024-12-15T10:30:00Z",
  "items": [
    {
      "name": "owner/repo",
      "url": "https://github.com/owner/repo",
      "summary": "项目名 + 做什么 + 为什么值得关注的中文摘要",
      "stars": 12345,
      "language": "Python",
      "topics": ["llm", "agent"]
    }
  ]
}
```

字段说明：

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `source` | string | 是 | 固定为 `github_trending` |
| `skill` | string | 是 | 固定为 `github-trending` |
| `collected_at` | string | 是 | ISO 8601 采集时间戳 |
| `items` | array | 是 | 采集到的仓库列表，按 stars 降序，最多 15 条 |
| `items[].name` | string | 是 | 仓库名，格式 `owner/repo` |
| `items[].url` | string | 是 | 仓库链接 |
| `items[].summary` | string | 是 | 中文摘要（项目名 + 做什么 + 为什么值得关注） |
| `items[].stars` | number | 是 | Star 数 |
| `items[].language` | string | 否 | 主要编程语言 |
| `items[].topics` | string[] | 否 | 主题标签列表 |
