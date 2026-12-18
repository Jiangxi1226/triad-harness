"""带 Harness 上下文压缩策略的 OpenHands Condenser。

在 OpenHands 原生 LLMSummarizingCondenser 之上补齐平台蓝图要求的压缩策略：
- ``soft`` / ``hard`` 双阈值：预算达到 soft 触发软压缩，超过 hard 强制压缩；
- ``offload``：超过单工具输出阈值的观测写入 ``<workspace>/.agent/context/*.txt``，
  摘要输入只保留“文件路径 + 头部摘要片段”；
- ``micro``：连续重复的工具输出折叠为一条占位说明；
- ``protect_tail``：保留末尾 N 条事件不参与压缩；
- ``cliff``：继承原生硬重置（hard_context_reset）兜底；
- 压缩前后触发 context.pre_compact / context.post_compact Hook，便于策略守卫、审批与留痕。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from openhands.sdk.context.condenser import LLMSummarizingCondenser
from openhands.sdk.context.condenser.base import CondensationRequirement
from openhands.sdk.context.condenser.utils import get_total_token_count
from openhands.sdk.event.condenser import Condensation
from openhands.sdk.event.llm_convertible import SystemPromptEvent
from openhands.sdk.llm import Message, TextContent
from openhands.sdk.utils import maybe_truncate
from pydantic import Field


class HarnessCondenser(LLMSummarizingCondenser):
    harness_ctx: dict[str, Any] | None = None
    # 会话级上下文/压缩配置：{"context": {...}, "compactor": {...}, "force_compact": bool}
    harness_config: dict[str, Any] | None = None
    force_compact: bool = False
    # context.pre_compact Hook 返回的压缩约束（由 compact-guard 注入摘要 system prompt）
    compact_context: list[str] = Field(default_factory=list)

    # ------------------------------------------------------------ 配置读取

    def _context_cfg(self) -> dict[str, Any]:
        raw = self.harness_config if isinstance(self.harness_config, dict) else {}
        ctx = raw.get("context") if isinstance(raw.get("context"), dict) else {}
        return ctx

    def _compactor_cfg(self) -> dict[str, Any]:
        raw = self.harness_config if isinstance(self.harness_config, dict) else {}
        comp = raw.get("compactor") if isinstance(raw.get("compactor"), dict) else {}
        return comp

    def _strategies(self) -> list[str]:
        raw = self._compactor_cfg().get("strategies")
        if isinstance(raw, list) and raw:
            return [str(item) for item in raw]
        return ["micro", "offload", "summarize", "cliff"]

    def _offload_threshold_chars(self) -> int:
        ctx = self._context_cfg()
        try:
            tokens = int(ctx.get("single_tool_output_tokens") or 20000)
        except (TypeError, ValueError):
            tokens = 20000
        return max(2000, tokens * 4)

    def _protect_tail(self) -> int:
        try:
            return max(0, int(self._context_cfg().get("protect_tail") or 0))
        except (TypeError, ValueError):
            return 0

    def _workspace(self) -> Path | None:
        ctx = self.harness_ctx if isinstance(self.harness_ctx, dict) else {}
        host = str(ctx.get("host_workspace") or "").strip()
        return Path(host) if host else None

    # ------------------------------------------------------------ 软阈值

    def condensation_requirement(self, view, agent_llm=None):  # noqa: ANN001, ANN201
        raw = self.harness_config if isinstance(self.harness_config, dict) else {}
        if self.force_compact or raw.get("force_compact"):
            # 手动压缩请求：一次性触发，压缩后清除标记
            self.force_compact = False
            if isinstance(self.harness_config, dict):
                self.harness_config = {**self.harness_config, "force_compact": False}
            return CondensationRequirement.HARD
        return super().condensation_requirement(view, agent_llm=agent_llm)

    def get_condensation_reasons(self, view, agent_llm=None):  # noqa: ANN001, ANN201
        reasons = super().get_condensation_reasons(view, agent_llm=agent_llm)
        if reasons or agent_llm is None:
            return reasons
        # soft 阈值：上下文用量超过 soft*limit 时按“用户请求压缩”通道触发，
        # 与 SDK 的未处理压缩请求保持一致（SDK 会按当前视图一半的规模裁剪）。
        ctx = self._context_cfg()
        try:
            soft = float(ctx.get("soft") or 0.70)
        except (TypeError, ValueError):
            soft = 0.70
        limit = self.max_tokens
        if not limit or len(view.events) <= self.keep_first + 4:
            return reasons
        try:
            total_tokens = get_total_token_count(view.events, agent_llm)
        except Exception:  # noqa: BLE001 - token 统计失败不能阻断主流程
            return reasons
        if total_tokens > int(limit * min(max(soft, 0.1), 0.99)):
            from openhands.sdk.context.condenser.llm_summarizing_condenser import Reason

            reasons.add(Reason.REQUEST)
        return reasons

    # ------------------------------------------------------------ 遗忘范围

    def _get_forgotten_events(self, view, agent_llm=None):  # noqa: ANN001, ANN201
        forgotten, offset = super()._get_forgotten_events(view, agent_llm=agent_llm)
        protect_tail = self._protect_tail()
        if protect_tail and forgotten:
            system_idx = None
            for idx, event in enumerate(view.events):
                if isinstance(event, SystemPromptEvent):
                    system_idx = idx
                    break
            keep_prefix = (system_idx + 1) if system_idx is not None else self.keep_first
            max_forget = max(keep_prefix, len(view.events) - protect_tail)
            if offset >= max_forget:
                return [], offset
            allowed = max_forget - offset
            if len(forgotten) > allowed:
                forgotten = forgotten[:allowed]
        return forgotten, offset

    # ------------------------------------------------------------ 预处理（micro / offload）

    def _prepare_event_strings(self, forgotten_events: Sequence[Any], max_event_str_length: int | None) -> list[str]:
        strategies = set(self._strategies())
        event_strings: list[str] = []
        offload_limit = self._offload_threshold_chars()
        workspace = self._workspace()
        seen_previous = ""
        duplicate_count = 0
        offloaded: list[dict[str, Any]] = []
        for event in forgotten_events:
            raw = str(event)
            if "micro" in strategies and raw and raw == seen_previous:
                duplicate_count += 1
                continue
            if duplicate_count:
                event_strings.append(f"[micro] 上一段重复输出已折叠 ×{duplicate_count}")
                duplicate_count = 0
            seen_previous = raw
            text = maybe_truncate(raw, truncate_after=max_event_str_length)
            if "offload" in strategies and len(text) > offload_limit:
                event_id = str(getattr(event, "id", "") or f"ev{len(event_strings)}")
                path = self._write_offload(workspace, event_id, text)
                head = text[: min(1200, offload_limit // 4)]
                tail = text[-400:]
                location = str(path) if path else f".agent/context/{event_id}.txt"
                summary = (
                    f"[offload] 原始输出 {len(text)} 字符已完整落盘到 {location}\n"
                    f"--- 头部摘要 ---\n{head}\n--- 尾部片段 ---\n{tail}"
                )
                offload = {"event_id": event_id, "chars": len(text), "path": location}
                offloaded.append(offload)
                event_strings.append(summary)
            else:
                event_strings.append(text)
        if duplicate_count:
            event_strings.append(f"[micro] 上一段重复输出已折叠 ×{duplicate_count}")
        if offloaded and isinstance(self.harness_ctx, dict):
            try:
                from . import harness_runtime

                harness_runtime.emit_hook_event(self.harness_ctx, "context.offload", {
                    "files": [item["path"] for item in offloaded][:20],
                    "count": len(offloaded),
                })
            except Exception:  # noqa: BLE001 - 留痕失败不影响压缩
                pass
        return event_strings

    @staticmethod
    def _write_offload(workspace: Path | None, event_id: str, text: str) -> str | None:
        if workspace is None:
            return None
        safe_id = re.sub(r"[^A-Za-z0-9_.-]", "_", event_id)[:80] or "event"
        try:
            folder = workspace / ".agent" / "context"
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / f"offload-{safe_id}.txt"
            target.write_text(text, encoding="utf-8")
            return target.relative_to(workspace).as_posix()
        except Exception:  # noqa: BLE001 - 落盘失败时退回内存截断
            return None

    # ------------------------------------------------------------ 摘要生成

    def _capture_pre_compact(self, harness_runtime: Any, ctx: dict[str, Any], payload: dict[str, Any]) -> None:
        """触发 context.pre_compact Hook，并把 compress-guard 返回的约束文本保存下来。"""
        self.compact_context = []
        try:
            result = harness_runtime.emit_hook_event(ctx, "context.pre_compact", payload) or {}
        except Exception:  # noqa: BLE001 - Hook 失败不影响压缩
            return
        raw = result.get("additional_context")
        if raw is None:
            raw = result.get("additionalContext")
        items = raw if isinstance(raw, list) else ([raw] if raw else [])
        self.compact_context = [str(item).strip() for item in items if str(item).strip()][:10]

    def _build_summary_messages(self, event_strings: Sequence[str]) -> list[Message]:
        messages = super()._build_summary_messages(event_strings)
        constraints = list(getattr(self, "compact_context", None) or [])
        if not constraints or not messages:
            return messages
        extra = "\n\n## 平台压缩约束（必须遵守）\n" + "\n".join(f"- {item}" for item in constraints)
        first = messages[0]
        content = list(getattr(first, "content", []) or [])
        base_text = str(getattr(content[0], "text", "") if content else "")
        return [Message(role="system", content=[TextContent(text=base_text + extra)]), *messages[1:]]

    def _generate_condensation(self, forgotten_events, summary_offset, max_event_str_length=None):  # noqa: ANN001, ANN201
        if not forgotten_events:
            raise ValueError("No events to condense.")
        event_strings = self._prepare_event_strings(forgotten_events, max_event_str_length)
        messages = self._build_summary_messages(event_strings)
        try:
            llm_response = self.llm.generate(messages=messages, store=False)
        except Exception as exc:  # noqa: BLE001
            from openhands.sdk.context.condenser.base import NoCondensationAvailableException

            raise NoCondensationAvailableException(f"Summarization LLM call failed: {exc}") from exc
        summary = None
        if llm_response.message.content:
            first = llm_response.message.content[0]
            if isinstance(first, TextContent):
                summary = first.text
        return Condensation(
            forgotten_event_ids={event.id for event in forgotten_events},
            summary=summary, summary_offset=summary_offset, llm_response_id=llm_response.id,
        )

    async def _agenerate_condensation(self, forgotten_events, summary_offset, max_event_str_length=None):  # noqa: ANN001, ANN201
        if not forgotten_events:
            raise ValueError("No events to condense.")
        event_strings = self._prepare_event_strings(forgotten_events, max_event_str_length)
        messages = self._build_summary_messages(event_strings)
        try:
            llm_response = await self.llm.agenerate(messages=messages, store=False)
        except Exception as exc:  # noqa: BLE001
            from openhands.sdk.context.condenser.base import NoCondensationAvailableException

            raise NoCondensationAvailableException(f"Summarization LLM call failed: {exc}") from exc
        summary = None
        if llm_response.message.content:
            first = llm_response.message.content[0]
            if isinstance(first, TextContent):
                summary = first.text
        return Condensation(
            forgotten_event_ids={event.id for event in forgotten_events},
            summary=summary, summary_offset=summary_offset, llm_response_id=llm_response.id,
        )

    # ------------------------------------------------------------ Hook 埋点

    def get_condensation(self, view, agent_llm=None):  # noqa: ANN001, ANN201
        from . import harness_runtime

        ctx = self.harness_ctx
        if ctx:
            self._capture_pre_compact(harness_runtime, ctx, {
                "events": len(view.events), "max_size": self.max_size, "max_tokens": self.max_tokens,
                "strategies": self._strategies(),
            })
        else:
            self.compact_context = []
        result = super().get_condensation(view, agent_llm=agent_llm)
        if ctx:
            harness_runtime.emit_hook_event(ctx, "context.post_compact", {
                "events": len(view.events), "condensation": type(result).__name__,
                "forgotten": len(getattr(result, "forgotten_event_ids", []) or []),
                "strategies": self._strategies(),
            })
        return result

    async def aget_condensation(self, view, agent_llm=None):  # noqa: ANN001, ANN201
        from . import harness_runtime

        ctx = self.harness_ctx
        if ctx:
            self._capture_pre_compact(harness_runtime, ctx, {
                "events": len(view.events), "max_size": self.max_size, "max_tokens": self.max_tokens,
                "strategies": self._strategies(),
            })
        else:
            self.compact_context = []
        result = await super().aget_condensation(view, agent_llm=agent_llm)
        if ctx:
            harness_runtime.emit_hook_event(ctx, "context.post_compact", {
                "events": len(view.events), "condensation": type(result).__name__,
                "forgotten": len(getattr(result, "forgotten_event_ids", []) or []),
                "strategies": self._strategies(),
            })
        return result
