---
name: tech-summary
description: 当需要对采集的技术内容进行深度分析总结时使用此技能
allowed-tools: Read, Grep, Glob, WebFetch
---

# 技术深度分析总结技能

## 使用场景

当需要对 `knowledge/raw/` 下已采集的技术内容（GitHub Trending / Hacker News）进行深度分析时使用本技能。适用于为采集结果提炼中文摘要、技术亮点、评分与标签，并识别趋势，为后续结构化知识条目生成提供输入。

## 执行步骤

1. **读取最新采集文件**：定位 `knowledge/raw/` 下最新的采集文件（如 `github-trending-YYYY-MM-DD.json`），读取全部项目条目。
2. **逐条深度分析**：对每个项目进行深度分析，产出：
   - 中文摘要：不超过 50 字；
   - 技术亮点：2-3 个，用事实（功能、数据、兼容性等）说话，不写空泛评价；
   - 评分：1-10 分，附评分理由；
   - 标签建议：AI/LLM/Agent 领域标签列表。
3. **趋势发现**：跨项目归纳共同主题与新概念，形成趋势洞察。
4. **输出分析结果 JSON**：将分析结果与趋势发现写入 `knowledge/raw/` 对应分析文件。

## 评分标准

| 分数 | 含义 |
| --- | --- |
| 9-10 | 改变格局：颠覆性创新，可能重塑领域方向 |
| 7-8 | 直接有帮助：对开发者有明确实用价值 |
| 5-6 | 值得了解：有价值但非必需，方向值得关注 |
| 1-4 | 可略过：价值有限，仅作了解 |

**约束**：15 个项目中 9-10 分的条目不超过 2 个。

## 注意事项

- 禁止修改或删除 `knowledge/raw/` 中已有的原始采集数据，分析结果另存为新文件。
- 摘要需控制在 50 字以内，精炼准确。
- 技术亮点必须基于事实，避免空泛的主观评价。
- 评分需严格遵守上述标准，9-10 分条目不超过 2 个。
- 禁止裸 `print()`，统一使用 `logging` 输出日志。
- 遵循 PEP 8，行宽不超过 88 字符，命名使用 `snake_case`。

## 输出格式

输出 JSON 文件保存到 `knowledge/raw/<原始文件名>.analysis.json`，结构如下：

```json
{
  "source": "github_trending",
  "skill": "tech-summary",
  "analyzed_at": "2024-12-15T11:00:00Z",
  "items": [
    {
      "name": "owner/repo",
      "url": "https://github.com/owner/repo",
      "summary": "不超过 50 字的中文摘要",
      "highlights": [
        "基于事实的技术亮点 1",
        "基于事实的技术亮点 2",
        "基于事实的技术亮点 3"
      ],
      "score": 7,
      "score_reason": "评分理由",
      "tags": ["llm", "agent"]
    }
  ],
  "trends": {
    "common_themes": ["共同主题 1", "共同主题 2"],
    "new_concepts": ["新概念 1"]
  }
}
```

字段说明：

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `source` | string | 是 | 来源，继承自原始采集数据（`github_trending` 或 `hacker_news`） |
| `skill` | string | 是 | 固定为 `tech-summary` |
| `analyzed_at` | string | 是 | ISO 8601 分析时间戳 |
| `items` | array | 是 | 逐条分析结果 |
| `items[].name` | string | 是 | 项目名，格式 `owner/repo` |
| `items[].url` | string | 是 | 项目链接 |
| `items[].summary` | string | 是 | 中文摘要，不超过 50 字 |
| `items[].highlights` | string[] | 是 | 技术亮点，2-3 个，基于事实 |
| `items[].score` | number | 是 | 评分，1-10 整数 |
| `items[].score_reason` | string | 是 | 评分理由 |
| `items[].tags` | string[] | 是 | 标签建议列表 |
| `trends` | object | 否 | 趋势发现结果 |
| `trends.common_themes` | string[] | 否 | 跨项目的共同主题 |
| `trends.new_concepts` | string[] | 否 | 值得关注的新概念 |
