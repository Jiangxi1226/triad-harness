"""OpenHands 自迭代 Critic：用平台验收结果驱动 Agent 自己继续修复。

OpenHands 的 Agent 支持 ``critic`` + ``IterativeRefinementConfig``：Agent 调用
FinishAction 时先跑 critic；分数低于阈值就把 followup 作为用户消息注入，让
同一 Conversation 继续执行。这里把 ``check_workspace`` 的验收报告作为评分依据，
不改 SDK 源码，也不额外消耗一次模型评审。
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from openhands.sdk.critic.base import CriticBase, CriticResult
from openhands.sdk.event import LLMConvertibleEvent
from pydantic import Field, PrivateAttr


MAX_PENDING_PARAGRAPHS = 10


def pending_paragraphs(workspace: Path) -> list[str]:
    """交付稿里仍只有“待补充”的段落；用于 critic 判断是否真的做完。"""
    from docx import Document

    docs = sorted(Path(workspace).glob("审计底稿_*.docx"),
                  key=lambda path: path.stat().st_mtime, reverse=True)
    if not docs:
        return []
    doc = Document(str(docs[0]))
    texts = [p.text.strip() for p in doc.paragraphs if "待补充" in p.text]
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                texts.extend(p.text.strip() for p in cell.paragraphs if "待补充" in p.text)
    return [text for text in texts if text]


class WorkspaceAcceptanceCritic(CriticBase):
    """按工作区交付物打分：通过=1.0，未通过=0.0；连续无改善时停止自迭代。

    对审计底稿等有质量档案的任务，直接按最终目标（target）检查，而不是先按
    较低的 floor 门槛放行；否则会出现“最低门槛通过就结束”的低质量交付。
    """

    workspace: str = Field(description="本轮运行的工作区绝对路径")
    profile: str = Field(default="audit_sheet", description="质量档案名，来自 config/quality_profiles.json")
    max_failures: int = Field(default=8, ge=1, le=50, description="反馈给 Agent 的失败项上限")
    _last_count: int | None = PrivateAttr(default=None)
    _last_failed_ids: set[str] = PrivateAttr(default_factory=set)
    _last_fingerprint: tuple[str, ...] | None = PrivateAttr(default=None)
    _last_pending: int | None = PrivateAttr(default=None)

    def evaluate(
        self, events: Sequence[LLMConvertibleEvent], git_patch: str | None = None
    ) -> CriticResult:
        del events, git_patch  # 交付验收只看工作区，不依赖对话事件
        from .acceptance import check_workspace

        report = check_workspace(Path(self.workspace), profile=self.profile, use_target=True)
        if report.get("skipped"):
            self._last_count = None
            self._last_failed_ids = set()
            self._last_fingerprint = None
            self._last_pending = None
            return CriticResult(score=1.0, message="当前没有需要验收的交付物", metadata={"acceptance": report})
        if report.get("ok"):
            pending = pending_paragraphs(Path(self.workspace))
            if len(pending) <= MAX_PENDING_PARAGRAPHS:
                self._last_count = None
                self._last_failed_ids = set()
                self._last_fingerprint = None
                self._last_pending = None
                return CriticResult(score=1.0, message="产物验收通过", metadata={"acceptance": report})
            stalled = self._last_pending is not None and len(pending) >= self._last_pending
            self._last_pending = len(pending)
            if stalled:
                # 不在“待补充没减少”时直接放行：交给 max_iterations 兜底，
                # 让模型还有机会换方法补齐，避免带着大量待补充被当成完成。
                return CriticResult(
                    score=0.0,
                    message=f"仍有 {len(pending)} 个字段只写了待补充且本轮未减少，请换一种方式补齐",
                    metadata={"acceptance": report, "pending": pending[: self.max_failures], "stalled_pending": True},
                )
            return CriticResult(
                score=0.0,
                message=f"验收已通过，但仍有 {len(pending)} 个字段只写了待补充，需要补齐",
                metadata={"acceptance": report, "pending": pending[: self.max_failures]},
            )
        failures = list(report.get("failures") or ["未通过自动验收"])
        self._last_pending = None
        failed_ids = {item["id"] for item in report.get("checks") or [] if not item.get("ok")}
        fingerprint = tuple(str(item) for item in report.get("fingerprint") or [])
        improved = bool(
            self._last_count is not None
            and (
                len(failures) < self._last_count
                or failed_ids < self._last_failed_ids
                or (fingerprint and self._last_fingerprint is not None
                    and fingerprint != self._last_fingerprint)
            )
        )
        stalled = self._last_count is not None and not improved
        self._last_count = len(failures)
        self._last_failed_ids = failed_ids
        self._last_fingerprint = fingerprint
        if stalled:
            # 同样不提前放行：由 max_iterations 限制总次数，保留最后一轮修复机会。
            return CriticResult(
                score=0.0,
                message="连续两轮失败项无改善，请换一种修复方式；不要只重复上一轮操作",
                metadata={"acceptance": report, "failures": failures, "stalled": True},
            )
        return CriticResult(
            score=0.0,
            message="；".join(failures[: self.max_failures]),
            metadata={"acceptance": report, "failures": failures},
        )

    def get_followup_prompt(self, critic_result: CriticResult, iteration: int) -> str:
        pending = [str(item) for item in (critic_result.metadata or {}).get("pending") or []]
        if pending:
            return (
                "本轮验收已通过，但仍有字段只写了“待补充”。先用天罡 MCP、年报/季报和联网搜索补齐：\n"
                + "\n".join(f"- {item}" for item in pending[: self.max_failures])
                + "\n工具列表里有 mcp__finance__* 时，带“天罡”的字段必须调用；没有 finance 工具时"
                  "直接用年报/季报/联网结果并注明“已查来源：…”，仍无来源的写明已查来源，不要删除模板文字。"
            )
        report = (critic_result.metadata or {}).get("acceptance") or {}
        if report:
            from .acceptance import format_feedback

            text = format_feedback(report, max_items=5, compact=True)
            text = text.replace(
                "上一轮交付未通过自动验收。",
                f"上一轮交付未通过自动验收（第 {iteration} 次自检）。",
                1,
            )
            return (
                text
                + "\n页码/来源写在对应分析句或关键数字附近，不要只在文末列来源，也不要用方括号包引用。"
                + "\n不要只满足最低通过线：正文≥5000 汉字、页码/来源≥45 处、待补充≤5 处且写明原因、"
                  "每个模板主题 2-4 句实质分析后再 finish。"
                + "\n缺失内容写“待补充”，不要编造。"
            )
        failures: list[str] = []
        if critic_result.metadata:
            failures = [str(item) for item in critic_result.metadata.get("failures") or []]
        lines = [
            f"上一轮交付未通过自动验收（第 {iteration} 次自检）。请只修复下列问题，不要重做已通过的部分：",
            "",
        ]
        lines.extend(f"- {item}" for item in failures[: self.max_failures])
        lines.extend([
            "",
            "修复后重新运行对应的 office_verify_* 工具，确认 ok=true 后再调用 finish。",
            "页码/来源写在对应分析句或关键数字附近，不要只在文末列来源，也不要用方括号包引用。",
            "不要只满足最低通过线；缺失内容写“待补充”，不要编造。",
        ])
        return "\n".join(lines)
