import { useMemo, useState } from "react";
import { Button, Input, Tooltip } from "antd";
import { CheckCircleOutlined, CloseCircleOutlined, EditOutlined, MessageOutlined, MinusCircleOutlined } from "@ant-design/icons";
import { showApiError } from "../api/client";
import { useDecideApproval } from "../api/queries";
import type { ActionRequest, Approval, Decision, EditedAction } from "../api/types";
import { useCan } from "../lib/can";
import { formatDateTime, truncate } from "../lib/format";
import { feedback } from "../lib/feedback";
import { DECISION_HINT, DECISION_RESULT_LABEL, toolLabel } from "../lib/labels";
import { toPrettyJson, tryFormatJson } from "../lib/code";
import { ApprovalStatusTag, DecisionTag } from "./StatusTags";
import { JsonEditor } from "./JsonEditor";

export function parseActionRequests(summary: string | null | undefined): ActionRequest[] {
  if (!summary) return [];
  try {
    const parsed: unknown = JSON.parse(summary);
    if (parsed && typeof parsed === "object" && Array.isArray((parsed as { action_requests?: unknown }).action_requests)) {
      return ((parsed as { action_requests?: unknown[] }).action_requests ?? []).filter(
        (item): item is ActionRequest => !!item && typeof item === "object" && typeof (item as { name?: unknown }).name === "string",
      );
    }
  } catch {
    return [];
  }
  return [];
}

/** 一句话说明这项操作要做什么：写入哪个文件、执行什么命令 */
export function describeRequest(request: ActionRequest): string {
  const args = request.args ?? {};
  if (typeof args.file_path === "string") return String(args.file_path);
  if (typeof args.path === "string") return String(args.path);
  if (typeof args.command === "string") return truncate(String(args.command).replace(/\s+/g, " "), 120);
  if (typeof args.pattern === "string") return truncate(String(args.pattern), 120);
  return truncate(JSON.stringify(args), 120);
}

interface Props {
  approval: Approval;
  /** 决断后刷新 */
  onDecided?: () => void;
  /** 紧凑模式只显示第一项操作的摘要 */
  compact?: boolean;
}

type Mode = "edit" | "respond" | null;

export function ApprovalCard({ approval, onDecided, compact = false }: Props) {
  const decide = useDecideApproval();
  const canDecide = useCan()("approvals", "decide");
  const [mode, setMode] = useState<Mode>(null);
  const [note, setNote] = useState("");
  const [editedArgs, setEditedArgs] = useState("");
  const requests = useMemo(() => parseActionRequests(approval.summary), [approval.summary]);
  const pending = approval.status === "pending";
  const actionable = pending && approval.run_status === "waiting_approval";
  const allowed = approval.allowed_decisions?.length ? approval.allowed_decisions : (["approve", "reject"] as Decision[]);
  const busy = decide.isPending;

  const submit = async (decision: Decision, editedAction?: EditedAction) => {
    const message = note.trim();
    if (decision === "respond" && !message) {
      feedback.error("请先写下要回复的内容");
      return;
    }
    try {
      await decide.mutateAsync({ approvalId: approval.id, runId: approval.run_id, decision, note: message, editedAction });
      feedback.success(DECISION_RESULT_LABEL[decision] ?? "已处理");
      setMode(null);
      setNote("");
      onDecided?.();
    } catch (error) {
      showApiError(error);
    }
  };

  const startEdit = () => {
    const first = requests[0] ?? { name: "", args: {} };
    setEditedArgs(JSON.stringify(first.args ?? {}, null, 2));
    setMode("edit");
  };

  const startRespond = () => {
    setNote("");
    setMode("respond");
  };

  const editArgs = useMemo(() => tryFormatJson(editedArgs), [editedArgs]);

  return (
    <div className={`approval-card ${pending ? "" : "is-settled"}`}>
      <div className="approval-card-head">
        <ApprovalStatusTag status={approval.status} />
        <span className="approval-card-head-title" title={approval.title}>
          {pending ? "需要你确认这项操作" : approval.title}
        </span>
        {!pending && approval.decision && <DecisionTag decision={approval.decision} />}
      </div>
      <div className="approval-card-body">
        {requests.length === 0 ? (
          <pre className="mono" style={{ margin: 0, whiteSpace: "pre-wrap", wordBreak: "break-word", color: "var(--text-2)" }}>
            {approval.summary || "（没有附带的说明）"}
          </pre>
        ) : (
          (compact ? requests.slice(0, 1) : requests).map((request, index) => (
            <div key={`${request.name}-${index}`} className="action-request">
              <div className="action-request-head">
                <span className="chip" style={{ color: "var(--purple)", background: "var(--purple-soft)" }}>
                  {toolLabel(request.name)}
                </span>
                <span className="mono" style={{ color: "var(--text-3)" }}>
                  {request.name}
                </span>
                <span className="truncate" style={{ flex: 1, color: "var(--text-2)" }} title={describeRequest(request)}>
                  {describeRequest(request)}
                </span>
                {requests.length > 1 && <span className="text-tertiary">第 {index + 1} 项</span>}
              </div>
              {!compact && (
                <div className="action-request-body">
                  {request.description && request.description !== `Tool execution requires approval` && (
                    <div className="text-secondary" style={{ fontSize: 12, marginBottom: 6 }}>
                      {request.description}
                    </div>
                  )}
                  <JsonEditor value={toPrettyJson(request.args)} language="json" height={Math.min(60 + toPrettyJson(request.args).split("\n").length * 18, 360)} />
                </div>
              )}
            </div>
          ))
        )}
        {compact && requests.length > 1 && (
          <div className="text-tertiary" style={{ fontSize: 12 }}>
            还有 {requests.length - 1} 项操作，打开详情查看
          </div>
        )}

        {!pending && (
          <div className="msg-meta">
            {approval.decided_at && <span>处理于 {formatDateTime(approval.decided_at)}</span>}
            {approval.note && <span style={{ color: "var(--text-2)" }}>备注：{approval.note}</span>}
            {approval.decision === "edit" && approval.edited_action && (
              <Tooltip title={toPrettyJson(approval.edited_action.args)}>
                <span>按修改后的参数执行</span>
              </Tooltip>
            )}
          </div>
        )}

        {pending && !actionable && (
          <div className="notice-card is-warning">
            <div className="notice-card-body">
              <div className="notice-card-title">所属运行已结束，这条审批不能再处理</div>
              <div className="notice-card-desc">运行状态：{approval.run_status ?? "未知"}</div>
            </div>
          </div>
        )}

        {pending && actionable && canDecide && (
          <>
            <div className="decision-bar">
              {allowed.includes("approve") && (
                <Button type="primary" icon={<CheckCircleOutlined />} loading={busy} disabled={!!mode} onClick={() => void submit("approve")}>
                  批准
                </Button>
              )}
              {allowed.includes("edit") && (
                <Tooltip title={DECISION_HINT.edit}>
                  <Button icon={<EditOutlined />} disabled={busy} type={mode === "edit" ? "default" : "text"} onClick={() => (mode === "edit" ? setMode(null) : startEdit())}>
                    修改后执行
                  </Button>
                </Tooltip>
              )}
              {allowed.includes("respond") && (
                <Tooltip title={DECISION_HINT.respond}>
                  <Button icon={<MessageOutlined />} disabled={busy} type={mode === "respond" ? "default" : "text"} onClick={() => (mode === "respond" ? setMode(null) : startRespond())}>
                    回复并继续
                  </Button>
                </Tooltip>
              )}
              <span className="decision-bar-spacer" />
              {allowed.includes("reject") && (
                <Tooltip title={DECISION_HINT.reject}>
                  <Button danger icon={<MinusCircleOutlined />} disabled={busy} onClick={() => void submit("reject")}>
                    拒绝
                  </Button>
                </Tooltip>
              )}
            </div>
            {mode === null && (
              <Input.TextArea
                rows={2}
                maxLength={2000}
                value={note}
                onChange={(event) => setNote(event.target.value)}
                placeholder="备注（可选）：写明批准或拒绝的理由，会记入审计"
              />
            )}
            {mode === "edit" && (
              <div className="anim-fade-in" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                <div className="decision-helper">
                  改好参数后执行。
                  {requests.length > 1 ? "修改只作用于第 1 项操作，其余照原样批准。" : "工具名不能改，只能改参数。"}
                </div>
                <Input.TextArea
                  value={editedArgs}
                  onChange={(event) => setEditedArgs(event.target.value)}
                  autoSize={{ minRows: 4, maxRows: 14 }}
                  style={{ fontFamily: "var(--font-mono)", fontSize: 12.5 }}
                  status={editArgs ? undefined : "error"}
                  aria-label="修改后的参数"
                />
                {!editArgs && <div style={{ color: "var(--error)", fontSize: 12 }}>参数不是合法的 JSON</div>}
                <div className="decision-bar">
                  <Button
                    type="primary"
                    icon={<CheckCircleOutlined />}
                    loading={busy}
                    disabled={!editArgs}
                    onClick={() =>
                      void submit("edit", { name: requests[0]?.name ?? "", args: JSON.parse(editedArgs) as Record<string, unknown> })
                    }
                  >
                    按修改后的参数执行
                  </Button>
                  <Button disabled={busy} onClick={() => setMode(null)}>
                    取消
                  </Button>
                </div>
              </div>
            )}
            {mode === "respond" && (
              <div className="anim-fade-in" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                <div className="decision-helper">不执行这项操作，把下面的话交给助手，换个做法继续。</div>
                <Input.TextArea
                  rows={3}
                  maxLength={2000}
                  value={note}
                  onChange={(event) => setNote(event.target.value)}
                  placeholder="例如：不要直接改线上配置，先给出变更方案让我确认"
                  autoFocus
                />
                <div className="decision-bar">
                  <Button type="primary" icon={<MessageOutlined />} loading={busy} disabled={!note.trim()} onClick={() => void submit("respond")}>
                    发送并继续
                  </Button>
                  <Button disabled={busy} onClick={() => setMode(null)}>
                    取消
                  </Button>
                </div>
              </div>
            )}
            <div className="msg-meta">
              <CloseCircleOutlined />
              <span>拒绝会直接结束本次运行；其余三种都会让运行继续。</span>
            </div>
          </>
        )}
        {pending && actionable && !canDecide && (
          <div className="text-tertiary" style={{ fontSize: 12 }}>
            当前角色只能查看，没有处理审批的权限
          </div>
        )}
      </div>
    </div>
  );
}
