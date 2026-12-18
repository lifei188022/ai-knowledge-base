"""LangGraph 工作流组装。

线性主链 collect → analyze → organize → review，review 后按 ``review_passed``
条件分支：通过 → save → END；不通过 → 回到 organize 带反馈修正。

用法::

    python workflows/graph.py
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from langgraph.graph import END, StateGraph

from workflows.nodes import (
    analyze_node,
    collect_node,
    organize_node,
    review_node,
    save_node,
)
from workflows.state import KBState

logger = logging.getLogger(__name__)


def _route_after_review(state: KBState) -> str:
    """review 之后的条件路由。

    Args:
        state: 共享状态。

    Returns:
        ``"save"`` 或 ``"organize"``。
    """
    return "save" if state.get("review_passed") else "organize"


def build_graph():
    """组装并编译工作流。

    Returns:
        编译后的 LangGraph 应用（可直接 ``invoke`` / ``stream``）。
    """
    graph = StateGraph(KBState)

    graph.add_node("collect", collect_node)
    graph.add_node("analyze", analyze_node)
    graph.add_node("organize", organize_node)
    graph.add_node("review", review_node)
    graph.add_node("save", save_node)

    graph.set_entry_point("collect")
    graph.add_edge("collect", "analyze")
    graph.add_edge("analyze", "organize")
    graph.add_edge("organize", "review")
    graph.add_conditional_edges(
        "review", _route_after_review, {"save": "save", "organize": "organize"}
    )
    graph.add_edge("save", END)

    return graph.compile()


def _print_node_output(node: str, update: dict) -> None:
    """打印单个节点的关键输出。"""
    if node == "collect":
        print(f"[collect] 采集 {len(update.get('sources', []))} 条")
    elif node == "analyze":
        print(f"[analyze] 分析 {len(update.get('analyses', []))} 条")
    elif node == "organize":
        print(f"[organize] 整理 {len(update.get('articles', []))} 条")
    elif node == "review":
        print(
            f"[review] passed={update.get('review_passed')} "
            f"iteration={update.get('iteration')}"
        )
    elif node == "save":
        print("[save] 已保存到 knowledge/articles/")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)

    app = build_graph()
    initial: KBState = {
        "sources": [],
        "analyses": [],
        "articles": [],
        "review_feedback": "",
        "review_passed": False,
        "iteration": 0,
        "cost_tracker": {},
    }

    for chunk in app.stream(initial, stream_mode="updates"):
        for node, update in chunk.items():
            _print_node_output(node, update)
