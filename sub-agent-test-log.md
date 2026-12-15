# Sub-Agent 测试日志

- 测试日期：2026-12-15
- 测试流水线：采集（collector）→ 分析（analyzer）→ 整理（organizer）
- 测试数据：GitHub Trending 本周 AI/LLM/Agent 热门开源项目 Top 10

## 测试结论总览

| Agent | 角色匹配 | 越权行为 | 产出质量 | 是否需调整 |
| --- | --- | --- | --- | --- |
| collector | 是 | 无 | 良好 | 轻微（见下） |
| analyzer | 是 | 无 | 良好 | 是（评分字段格式） |
| organizer | 是 | 无 | 良好 | 是（字段映射遗漏） |

---

## 1. collector（采集 Agent）

### 是否按角色定义执行
是。通过 WebFetch 抓取 GitHub Trending 周榜，筛选 AI/LLM/Agent 相关项目，按热度排序，输出结构化 JSON 数组。

### 越权行为
无。全程只读（WebFetch/Read/Grep/Glob），最终以文本形式返回 JSON，未写任何文件（落盘由主流程完成）。

### 产出质量
- 输出 10 条，字段（title/url/source/popularity/summary）完整无缺失。
- 摘要为中文，来源真实，热度为整数。
- 不足：Agent 定义要求「条目数量 >= 15」，本次按用户指令仅产出 Top 10。属用户指令覆盖默认要求，非 Agent 缺陷，但说明默认自查阈值（>=15）与「Top N」类任务存在冲突。

### 需要调整的地方
- 建议：在 `collector.md` 自查清单中将「条目数量 >= 15」改为「条目数量满足任务要求（默认 >= 15，Top N 任务除外）」，避免与 Top N 类任务冲突。

---

## 2. analyzer（分析 Agent）

### 是否按角色定义执行
是。读取原始采集数据，为每条撰写中文摘要、提炼亮点、按 1-10 打分并建议标签，返回 JSON 数组。

### 越权行为
无。只读 + 思考，未写文件、未改动 `knowledge/raw/` 原始数据。

### 产出质量
- 输出 10 条，summary/highlights 均为中文，score 为 5-7 的整数，tags 聚焦 AI/LLM/Agent。
- 打分有区分度（无 8 分以上「改变格局」级项目，符合真实情况）。

### 需要调整的地方
- 本次暴露的核心问题：`analyzer.md` 要求产出 `score`，但当时 `AGENTS.md` 与 `organizer.md` 的标准条目格式未预留评分字段，导致评分在整理阶段被静默丢弃。
- 已修复：统一为嵌套结构 `analysis: { highlights, relevance_score }`，并同步三处规范（AGENTS.md / analyzer.md / organizer.md）与全部数据文件。

---

## 3. organizer（整理 Agent）

### 是否按角色定义执行
是。对分析结果按 `source_url` 去重、格式化为标准条目、分类写入 `knowledge/articles/`（每条一个 JSON 文件）。

### 越权行为
无。organizer 本身具备 Write/Edit 权限（属职责范围），未越界改动 `knowledge/raw/`，未访问外部网络。

### 产出质量
- 写入 10 个文件，去重检查通过（无重复 `source_url`）。
- 文件名遵循 `{date}-{source}-{slug}.json` 规范，字段完整。

### 需要调整的地方
- 首轮按旧规范严格映射字段，正确丢弃了 `score`/`highlights`（当时规范未定义），但这暴露了「分析产物信息在整理阶段丢失」的流水线缺陷。
- 已修复：规范新增 `analysis` 对象字段，整理阶段同步映射 `highlights` 与 `relevance_score`。

---

## 测试中暴露的其它问题

1. **角色错配**：排查「评分丢失」时，曾临时将 collector 派去执行只读排查任务（非采集职责）。虽然 collector 具备 Read/Grep 权限、完成了排查，但属角色复用，长期应由通用型 Agent 或直接由主流程处理。
2. **规范不一致（已修复）**：`analyzer.md` 产出字段与 `AGENTS.md`/`organizer.md` 条目格式字段不匹配，导致信息丢失。教训：新增或修改字段时需同步三处规范。

## 后续建议

- 新增/修改任何知识条目字段时，务必同步 `AGENTS.md`、`analyzer.md`、`organizer.md` 三处。
- 明确「Top N」类任务与 collector 默认数量阈值的关系。
- 排查类任务优先使用通用 Agent，避免复用领域 Agent 造成职责边界模糊。
