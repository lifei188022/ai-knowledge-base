"""Supervisor 监督模式：Worker 生成报告，Supervisor 质量审核。

Worker 完成任务并输出 JSON 分析报告，Supervisor 从准确性、深度、格式
三个维度审核；不通过则带反馈重做，最多 ``max_retries`` 轮，超限强制返回。

用法::

    python patterns/supervisor.py "分析 MCP 协议在 AI Agent 生态中的作用"
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from pipeline.model_client import chat_json  # noqa: E402

logger = logging.getLogger(__name__)

PASS_THRESHOLD = 7
WORKER_SYSTEM = "你是 Worker Agent，负责完成任务并输出结构化 JSON 分析报告。"
SUPERVISOR_SYSTEM = "你是 Supervisor Agent，负责审核 Worker 的输出质量。"


def _coerce_score(value: object) -> int:
    """把评分规约到 1-10 的整数，非法值返回 0。"""
    if isinstance(value, bool):
        return 0
    try:
        return max(1, min(10, int(value)))
    except (TypeError, ValueError):
        return 0


def _coerce_bool(value: object) -> bool:
    """把布尔字段规约为 bool。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes", "通过", "是"}
    return False


def _run_worker(task: str, feedback: str = "") -> dict:
    """Worker：完成任务并输出 JSON 分析报告。

    Args:
        task: 任务描述。
        feedback: 上一轮审核反馈，非空时要求据此改进。

    Returns:
        Worker 生成的报告字典。
    """
    prompt = (
        "请完成以下任务，并输出 JSON 格式的分析报告，字段如下：\n"
        '{"summary": "中文摘要", "analysis": "详细分析", '
        '"key_points": ["要点1", "要点2"]}\n\n'
        f"任务: {task}"
    )
    if feedback:
        prompt += f"\n\n上一轮审核反馈（请据此改进）: {feedback}"
    return chat_json(prompt, system=WORKER_SYSTEM)


def _run_supervisor(task: str, report: dict) -> dict:
    """Supervisor：审核 Worker 输出并给出评分。

    Args:
        task: 原始任务描述。
        report: Worker 生成的报告字典。

    Returns:
        审核结果字典，含 ``passed``、``score``、``feedback``。
    """
    prompt = (
        "请审核以下 Worker 的分析报告。从准确性、深度、格式三个维度"
        "（各 1-10 分）综合评分，输出 JSON：\n"
        '{"passed": true/false, "score": 整数(1-10), "feedback": "审核意见"}\n'
        f"score >= {PASS_THRESHOLD} 视为通过。\n\n"
        f"任务: {task}\n"
        f"报告: {json.dumps(report, ensure_ascii=False)}"
    )
    result = chat_json(prompt, system=SUPERVISOR_SYSTEM)
    result["score"] = _coerce_score(result.get("score"))
    result["passed"] = _coerce_bool(result.get("passed"))
    result.setdefault("feedback", "")
    return result


def supervisor(task: str, max_retries: int = 3) -> dict:
    """Supervisor 监督模式主入口。

    循环执行 Worker → Supervisor 审核，通过（score >= 7）即返回；
    不通过则带反馈重做，超过 ``max_retries`` 轮后强制返回并附加警告。

    Args:
        task: 任务描述。
        max_retries: 最大审核轮数（默认 3）。

    Returns:
        字典，含 ``output``（最终报告）、``attempts``（实际轮数）、
        ``final_score``（最终评分）、``rounds``（每轮得分列表）；
        超限时额外含 ``warning``。
    """
    report: dict = {}
    feedback = ""
    final_score = 0
    attempts = 0
    rounds: list[int] = []

    for attempt in range(1, max_retries + 1):
        attempts = attempt
        report = _run_worker(task, feedback)
        review = _run_supervisor(task, report)
        final_score = review["score"]
        rounds.append(final_score)
        logger.info(
            "第 %d 轮审核：score=%d passed=%s",
            attempt,
            final_score,
            review["passed"],
        )
        if review["passed"] or final_score >= PASS_THRESHOLD:
            return {
                "output": report,
                "attempts": attempts,
                "final_score": final_score,
                "rounds": rounds,
            }
        feedback = review["feedback"] or "请提高准确性、深度与格式规范性。"

    warning = f"超过 {max_retries} 轮仍未通过（最终 score={final_score}），强制返回。"
    logger.warning(warning)
    result = {
        "output": report,
        "attempts": attempts,
        "final_score": final_score,
        "rounds": rounds,
    }
    result["warning"] = warning
    return result


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    task = " ".join(sys.argv[1:]) or "请分析 LangGraph 框架的优缺点和适用场景"

    print("=" * 50)
    print("Supervisor 监督模式测试")
    print("=" * 50)

    result = supervisor(task)

    for index, score in enumerate(result["rounds"], 1):
        print(f"  第 {index} 轮审核: 得分 {score}/10")

    preview = json.dumps(result["output"], ensure_ascii=False)
    if len(preview) > 60:
        preview = preview[:60] + "..."

    print()
    print("最终结果:")
    print(f"  审核轮次: {result['attempts']}")
    print(f"  最终得分: {result['final_score']}/10")
    print(f"  输出预览: {preview}")
    if "warning" in result:
        print(f"  警告: {result['warning']}")
