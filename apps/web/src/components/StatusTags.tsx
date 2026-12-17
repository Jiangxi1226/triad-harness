import { APPROVAL_STATUS_LABEL, APPROVAL_STATUS_TONE, DECISION_RESULT_LABEL, RUN_STATUS_HINT, RUN_STATUS_TONE, runStatusLabel } from "../lib/labels";
import { Chip, Pill, type Tone } from "./Tone";

interface RunStatusProps {
  status: string | null | undefined;
  /** 进行中的状态让圆点呼吸；列表里大量出现时可以关掉 */
  pulse?: boolean;
  variant?: "pill" | "chip";
}

const LIVE = new Set(["queued", "running"]);

export function RunStatusTag({ status, pulse = true, variant = "pill" }: RunStatusProps) {
  const tone = (RUN_STATUS_TONE[status ?? ""] ?? "neutral") as Tone;
  const live = pulse && !!status && LIVE.has(status);
  if (variant === "chip") {
    return (
      <Chip tone={tone}>
        <span className="chip-dot-row">
          {live && <span className="status-dot is-live" style={{ background: "currentColor" }} />}
          {runStatusLabel(status)}
        </span>
      </Chip>
    );
  }
  return (
    <Pill tone={tone} dot pulse={live}>
      {runStatusLabel(status)}
    </Pill>
  );
}

export function statusHint(status: string | null | undefined): string {
  return (status && RUN_STATUS_HINT[status]) || "";
}

export function ApprovalStatusTag({ status }: { status: string | null | undefined }) {
  const tone = (APPROVAL_STATUS_TONE[status ?? ""] ?? "neutral") as Tone;
  return (
    <Chip tone={tone}>
      <span className="chip-dot-row">
        {status === "pending" && <span className="status-dot is-live" style={{ background: "currentColor" }} />}
        {APPROVAL_STATUS_LABEL[status ?? ""] ?? status ?? "-"}
      </span>
    </Chip>
  );
}

/** 已处理的审批显示具体处理方式：已批准 / 已修改参数并执行 / 已回复 / 已拒绝 */
export function DecisionTag({ decision }: { decision: string | null | undefined }) {
  if (!decision) return <span className="text-tertiary">-</span>;
  const tone = (decision === "approve" || decision === "edit" || decision === "respond" ? "success" : decision === "reject" ? "error" : "neutral") as Tone;
  return <Chip tone={tone}>{DECISION_RESULT_LABEL[decision] ?? decision}</Chip>;
}
