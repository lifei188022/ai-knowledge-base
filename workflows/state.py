"""LangGraph 工作流的共享状态定义。

采用「报告式通信」原则：节点之间只传递结构化的摘要与结果，不传递原始
网页/采集数据，避免状态膨胀与跨节点耦合。

:class:`KBState` 使用 :class:`typing.TypedDict` 定义，供各工作流节点
读取与回写。
"""

from typing import TypedDict


class KBState(TypedDict):
    """知识库工作流的共享状态。

    每个字段都承载一份结构化「报告」而非原始数据：采集节点写入 sources，
    分析节点消费 sources 产出 analyses，整理节点再产出 articles。
    """

    # 采集到的原始条目（已做结构化摘要，非网页全文）。
    # 每项 dict 格式：{"source": str, "title": str, "url": str, "summary": str}
    sources: list[dict]

    # LLM 分析后的结构化结果。
    # 每项 dict 格式：{"title": str, "url": str, "summary": str,
    #                 "tags": list[str], "score": float（0-1）}
    analyses: list[dict]

    # 去重、校验后的标准知识条目。
    # 每项 dict 格式见 AGENTS.md 知识条目 JSON 结构
    # （id/title/source/source_url/summary/analysis/tags/status/published_at）
    articles: list[dict]

    # 审核反馈意见（一段中文摘要，供重做时参考）
    review_feedback: str

    # 审核是否通过（score >= 7 视为通过）
    review_passed: bool

    # 当前审核循环次数（从 0 起，最多 3 次）
    iteration: int

    # Token 用量追踪（结构化成本摘要，非逐条原始 usage）。
    # 格式：{"prompt_tokens": int, "completion_tokens": int, "total_cost": float}
    cost_tracker: dict
