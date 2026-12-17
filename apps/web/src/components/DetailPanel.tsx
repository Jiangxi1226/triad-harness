import { Button, Tabs, Tooltip } from "antd";
import { CloseOutlined, ExportOutlined, PauseCircleOutlined, StopOutlined } from "@ant-design/icons";
import { Link, useNavigate } from "react-router-dom";
import dayjs from "dayjs";
import { showApiError } from "../api/client";
import { useCancelRun, useCatalog, usePauseRun, useRun, useSessionArtifacts } from "../api/queries";
import type { Artifact, RunEvent, RunStatus } from "../api/types";
import type { ConnectionState } from "../hooks/useRunEvents";
import { useCan } from "../lib/can";
import { formatDurationSeconds, shortHash } from "../lib/format";
import { feedback } from "../lib/feedback";
import { useAuthStore } from "../stores/auth";
import { useUiStore } from "../stores/ui";
import { EventStream } from "./EventStream";
import { ApprovalsTab, SessionFilesTab, ToolCallsTab } from "./RunTabs";
import { RunStatusTag, statusHint } from "./StatusTags";

interface Props {
  sessionId: string;
  /** 最近一次运行；会话还没有运行过时为空 */
  runId: string | null;
  events: RunEvent[];
  connection: ConnectionState;
  liveStatus: RunStatus | null;
  onClose: () => void;
  onPreview: (artifact: Artifact) => void;
}

const CANCELLABLE = new Set(["queued", "running", "waiting_approval"]);

/** 会话右侧的详情面板：这个会话现存的文件、最近一次运行的执行记录、审批、摘要与工具调用 */
export function DetailPanel({ sessionId, runId, events, connection, liveStatus, onClose, onPreview }: Props) {
  const runQuery = useRun(runId ?? undefined);
  const filesQuery = useSessionArtifacts(sessionId);
  const catalog = useCatalog();
  const cancel = useCancelRun();
  const pause = usePauseRun();
  const can = useCan();
  const navigate = useNavigate();
  const userId = useAuthStore((state) => state.user?.user_id);
  const isAdmin = useAuthStore((state) => state.user?.role === "admin");
  const tab = useUiStore((state) => state.detailTab);
  const setTab = useUiStore((state) => state.setDetailTab);

  const run = runQuery.data?.run;
  const approvals = runQuery.data?.approvals ?? [];
  const files = filesQuery.data?.files ?? [];
  const status = liveStatus ?? run?.status ?? null;
  const scenarioTitle = catalog.data?.scenarios.find((item) => item.id === run?.scenario)?.title ?? run?.scenario ?? "运行";
  const sandboxLabel = catalog.data && run && catalog.data.sandbox.backend === run.sandbox ? catalog.data.sandbox.label : run?.sandbox;
  const canControl = !!run && can("runs", "cancel") && (run.owner_id === userId || isAdmin);
  const duration =
    run?.started_at && run?.finished_at
      ? dayjs(run.finished_at).diff(dayjs(run.started_at), "second", true)
      : typeof run?.meta.duration_s === "number"
        ? run.meta.duration_s
        : null;
  const runModel = run?.meta?.model as { name?: string; model?: string } | undefined;
  const activeTab = runId || tab === "files" ? tab : "files";

  const items = [
    { key: "files", label: `文件 ${files.length}`, children: <SessionFilesTab sessionId={sessionId} onPreview={onPreview} /> },
    ...(runId
      ? [
          { key: "events", label: "执行记录", children: <EventStream events={events} connection={connection} height="calc(100vh - 420px)" bare runLabel={shortHash(runId, 8)} /> },
          { key: "tool-calls", label: "工具调用", children: <ToolCallsTab runId={runId} /> },
          { key: "approvals", label: `审批 ${approvals.length}`, children: <ApprovalsTab runId={runId} runStatus={status} /> },
        ]
      : []),
  ];

  return (
    <aside className="detail-panel" aria-label="会话详情">
      <div className="detail-panel-head">
        {run && (
          <Tooltip title={statusHint(status)}>
            <span>
              <RunStatusTag status={status} variant="chip" />
            </span>
          </Tooltip>
        )}
        <span className="detail-panel-title" title={scenarioTitle}>
          {run ? scenarioTitle : "会话文件"}
        </span>
        {canControl && !!runId && status === "running" && (
          <Tooltip title="暂停">
            <Button type="text" size="small" icon={<PauseCircleOutlined />} loading={pause.isPending} onClick={() => pause.mutate({ runId }, { onSuccess: () => feedback.success("已请求暂停"), onError: showApiError })} />
          </Tooltip>
        )}
        {canControl && runId && status && CANCELLABLE.has(status) && (
          <Tooltip title="取消运行">
            <Button type="text" size="small" danger icon={<StopOutlined />} loading={cancel.isPending} onClick={() => cancel.mutate({ runId }, { onSuccess: () => feedback.success("已请求取消"), onError: showApiError })} />
          </Tooltip>
        )}
        {runId && (
          <Tooltip title="在独立页面打开">
            <Button type="text" size="small" icon={<ExportOutlined />} onClick={() => navigate(`/runs/${runId}`)} aria-label="在独立页面打开" />
          </Tooltip>
        )}
        <Button type="text" size="small" icon={<CloseOutlined />} onClick={onClose} aria-label="关闭详情面板" />
      </div>
      <div className="detail-panel-body">
        {run?.error && (
          <div className="notice-card is-error" style={{ marginBottom: 12 }}>
            <div className="notice-card-body">
              <div className="notice-card-title">执行出错</div>
              <div className="notice-card-desc mono">{run.error}</div>
            </div>
          </div>
        )}
        {run && status && status !== "done" && status !== "error" && (
          <div className="notice-card" style={{ marginBottom: 12 }}>
            <div className="notice-card-body">
              <div className="notice-card-desc">{statusHint(status)}</div>
              {status === "waiting_approval" && runId && (
                <Link to={`/inbox?run=${runId}`} style={{ fontSize: 12 }}>
                  去收件箱处理
                </Link>
              )}
            </div>
          </div>
        )}
        {run && (
          <dl className="meta-grid">
            <dt>模型</dt>
            <dd title={runModel?.model}>{runModel?.name ?? "平台默认"}</dd>
            <dt>沙箱</dt>
            <dd>{sandboxLabel ?? "-"}</dd>
            <dt>开始</dt>
            <dd>{run.started_at ? dayjs(run.started_at).format("HH:mm:ss") : "未开始"}</dd>
            <dt>耗时</dt>
            <dd>{formatDurationSeconds(duration)}</dd>
            <dt>工具调用</dt>
            <dd>{run.tool_calls ?? 0} 次</dd>
            <dt>运行 ID</dt>
            <dd className="mono">{runId ? shortHash(runId, 8) : "-"}</dd>
          </dl>
        )}
        <Tabs size="small" className="detail-tabs" activeKey={activeTab} onChange={setTab} items={items} />
      </div>
    </aside>
  );
}
