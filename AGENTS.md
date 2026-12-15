# AGENTS.md

## 项目概述

本项目是一个 AI 知识库助手：自动从 GitHub Trending 和 Hacker News 采集 AI/LLM/Agent 领域的技术动态，经 AI 分析提炼后结构化为 JSON 知识条目存储，并支持通过 Telegram 与飞书进行多渠道分发，帮助用户持续跟踪前沿技术进展。

## 技术栈

| 组件 | 说明 |
| --- | --- |
| Python | 3.11 |
| 编排框架 | OpenCode + 国产大模型 |
| 工作流引擎 | LangGraph |
| 分发/自动化 | OpenClaw |

## 编码规范

- 遵循 [PEP 8](https://peps.python.org/pep-0008/)，行宽不超过 88 字符
- 命名一律使用 `snake_case`（变量、函数、文件名）
- 所有公开函数/类使用 Google 风格 docstring（Args / Returns / Raises 分段）
- 禁止裸 `print()`，统一使用 `logging` 模块输出日志
- 类型注解尽量完整，复杂结构优先使用 `typing` 或 dataclass/Pydantic 定义

## 项目结构

```
ai-knowledge-base/
├── .opencode/
│   ├── agents/          # OpenCode agent 定义（采集/分析/整理）
│   └── skills/          # 可复用技能定义
├── knowledge/
│   ├── raw/             # 原始采集数据（未经分析）
│   └── articles/        # AI 分析后的结构化知识条目（JSON）
└── AGENTS.md            # 本文件
```

## 知识条目 JSON 格式

存储于 `knowledge/articles/` 下的每条知识条目遵循以下结构：

```json
{
  "id": "20241215-github-trending-0001",
  "title": "文章/项目标题",
  "source": "github_trending",
  "source_url": "https://github.com/owner/repo",
  "summary": "AI 生成的中文摘要",
  "analysis": {
    "highlights": "该内容的独特价值、创新点或值得关注之处",
    "relevance_score": 8
  },
  "tags": ["llm", "agent"],
  "status": "published",
  "published_at": "2024-12-15T10:30:00Z"
}
```

字段说明：

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | string | 是 | 全局唯一标识，建议格式 `<日期>-<来源>-<序号>` |
| `title` | string | 是 | 标题 |
| `source` | string | 是 | 来源：`github_trending` 或 `hacker_news` |
| `source_url` | string | 是 | 原始链接 |
| `summary` | string | 是 | AI 生成的中文摘要 |
| `analysis` | object | 否 | AI 分析结果对象，包含 `highlights` 与 `relevance_score` |
| `analysis.highlights` | string | 否 | 该内容的独特价值、创新点或值得关注之处 |
| `analysis.relevance_score` | number | 否 | 分析评分，1-10 之间的整数 |
| `tags` | string[] | 是 | 标签列表，聚焦 AI/LLM/Agent 领域 |
| `status` | string | 是 | 条目状态：`draft` / `published` / `archived` |
| `published_at` | string | 否 | ISO 8601 时间戳 |

## Agent 角色概览

| 角色 | 职责 | 输入 | 输出 |
| --- | --- | --- | --- |
| 采集（collector） | 从 GitHub Trending / Hacker News 抓取 AI/LLM/Agent 相关内容 | 目标平台 API / 网页 | `knowledge/raw/` 下的原始数据 |
| 分析（analyzer） | 对原始数据去重、分类、提炼摘要与标签 | `knowledge/raw/` 原始数据 | 结构化 JSON（待写入 `knowledge/articles/`） |
| 整理（curator） | 校验 JSON 规范、去重、维护状态，触发多渠道分发 | 结构化 JSON | Telegram / 飞书消息 |

## 红线（绝对禁止）

- 禁止提交任何 API Key、Token、Webhook URL 等敏感凭证到代码库
- 禁止裸 `print()` 调试，日志必须走 `logging`
- 禁止直接改写或删除 `knowledge/raw/` 中的原始采集数据
- 禁止破坏知识条目 JSON 结构或写入非规范字段
- 禁止在未去重的情况下重复发布同一 `source_url` 的内容
- 禁止向未配置/未授权的渠道（Telegram/飞书）发送消息
