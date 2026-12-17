import { useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { Button, Tabs, Tooltip } from "antd";
import { ArrowLeftOutlined, PauseCircleOutlined, StopOutlined } from "@ant-design/icons";
import dayjs from "dayjs";
import { showApiError } from "../api/client";
import { useCancelRun, useCatalog, usePauseRun, useRun } from "../api/queries";
import { useArtifactPreview } from "../components/ArtifactPreview";
import { ErrorNotice } from "../components/ErrorNotice";
import { EventStream } from "../components/EventStream";
import { HarnessPanel } from "../components/HarnessPanel";
import { PageLoading } from "../components/RequireAuth";
import { ApprovalsTab, ArtifactsTab, DigestTab, ToolCallsTab } from "../components/RunTabs";
import { ErrorState, PageHeader } from "../components/States";
import { TracePanel } from "../components/TracePanel";
import { RunStatusTag, statusHint } from "../components/StatusTags";
import { useRunEvents } from "../hooks/useRunEvents";
import { useCan } from "../lib/can";
import { formatDateTime, formatDurationSeconds, shortHash } from "../lib/format";
import { feedback } from "../lib/feedback";
import { SESSION_KIND_LABEL } from "../lib/labels";
import { useAuthStore } from "../stores/auth";

const CANCELLABLE = new Set(["queued", "running", "waiting_approval", "paused"]);

export function RunDetailPage() {
  const { runId = "" } = useParams<{ runId: string }>();
  const can = useCan();
  if (!can("runs", "read")) return <div className="page-body"><ErrorState title="没有查看运行的权限" error={new Error("当前角色看不到运行详情")} /></div>;
  return <RunDetail runId={runId} />;
}

function RunDetail({ runId }: { runId: string }) {
  const runQuery = useRun(runId);
  const catalog = useCatalog();
  const { events, status, connection } = useRunEvents(runId);
  const cancel = useCancelRun();
  const pause = usePauseRun();
  const can = useCan();
  const user = useAuthStore((state) => state.user);
  const navigate = useNavigate();
  const preview = useArtifactPreview();
  const [tab, setTab] = useState("artifacts");

  if (runQuery.isLoading) return <PageLoading />;
  const detail = runQuery.data;
  if (!detail) {
    return (
      <div className="page-body">
        <ErrorState title="无法加载这次运行" error={runQuery.error ?? new Error("运行不存在或已被删除")} onRetry={() => navigate("/console")} />
      </div>
    );
  }

  const run = detail.run;
  const liveStatus = status ?? run.status;
  const scenarioTitle = catalog.data?.scenarios.find((item) => item.id === run.scenario)?.title ?? run.scenario;
  const sandboxLabel = catalog.data && catalog.data.sandbox.backend === run.sandbox ? catalog.data.sandbox.label : run.sandbox;
  const canControl = can("runs", "cancel") && (run.owner_id === user?.user_id || user?.role === "admin");
  const duration =
    run.started_at && run.finished_at
      ? dayjs(run.finished_at).diff(dayjs(run.started_at), "second", true)
      : typeof run.meta.duration_s === "number"
        ? run.meta.duration_s
        : null;
  const backTarget = `/chat?session=${run.session_id}`;

  return (
    <div className="page-body is-narrow">
      <div className="page-stack">
      <PageHeader
        title={
          <span style={{ display: "inline-flex", alignItems: "center", gap: 10 }}>
            {scenarioTitle}
            <RunStatusTag status={liveStatus} variant="chip" />
          </span>
        }
        description={
          liveStatus && statusHint(liveStatus)
            ? `${statusHint(liveStatus)} · ${SESSION_KIND_LABEL[run.kind] ?? run.kind}`
            : undefined
        }
        extra={
          <>
            {canControl && liveStatus === "running" && (
              <Button icon={<PauseCircleOutlined />} loading={pause.isPending} onClick={() => pause.mutate({ runId }, { onSuccess: () => feedback.success("已请求暂停"), onError: showApiError })}>
                暂停
              </Button>
            )}
            {canControl && liveStatus && CANCELLABLE.has(liveStatus) && (
              <Button danger icon={<StopOutlined />} loading={cancel.isPending} onClick={() => cancel.mutate({ runId }, {
                onSuccess: (data) => feedback.success(data.run.status === "cancelled" ? "已停止" : "正在停止…"),
                onError: showApiError,
              })}>
                取消运行
              </Button>
            )}
            <Button icon={<ArrowLeftOutlined />} onClick={() => navigate(backTarget)}>
              回到会话
            </Button>
          </>
        }
      />
      {run.error && <ErrorNotice error={run.error} />}
      <dl className="meta-grid anim-fade-up">
        <dt>沙箱</dt>
        <dd>{sandboxLabel}</dd>
        <dt>场景</dt>
        <dd>{scenarioTitle}</dd>
        <dt>运行 ID</dt>
        <dd className="mono">
          {shortHash(run.id, 8)}
          <Tooltip title="复制完整 ID">
            <Button type="link" size="small" style={{ padding: "0 0 0 6px", height: "auto" }} onClick={() => void navigator.clipboard.writeText(run.id).then(() => feedback.success("已复制"))}>
              复制
            </Button>
          </Tooltip>
        </dd>
        <dt>创建</dt>
        <dd>{formatDateTime(run.created_at)}</dd>
        <dt>开始</dt>
        <dd>{formatDateTime(run.started_at)}</dd>
        <dt>结束</dt>
        <dd>{formatDateTime(run.finished_at)}</dd>
        <dt>耗时</dt>
        <dd>{formatDurationSeconds(duration)}</dd>
        <dt>工具调用</dt>
        <dd>{run.tool_calls} 次</dd>
        <dt>生成的文件</dt>
        <dd>{run.artifact_count ?? detail.artifacts.length} 个</dd>
      </dl>
      {run.input && (
        <div className="notice-card">
          <div className="notice-card-body">
            <div style={{ whiteSpace: "pre-wrap", color: "var(--text-highlight)" }}>{run.input}</div>
          </div>
        </div>
      )}
      <EventStream events={events} connection={connection} height={420} runLabel={shortHash(run.id, 8)} />
      <div className="panel">
        <div className="panel-body">
          <Tabs
            activeKey={tab}
            onChange={setTab}
            items={[
              { key: "artifacts", label: `生成的文件 ${detail.artifacts.length}`, children: <ArtifactsTab runId={runId} onPreview={(artifact) => void preview.open(artifact)} /> },
              { key: "approvals", label: `审批 ${detail.approvals.length}`, children: <ApprovalsTab runId={runId} runStatus={liveStatus} /> },
              { key: "harness", label: "代码工作流", children: <HarnessPanel runId={runId} runStatus={liveStatus} /> },
              { key: "digest", label: "摘要核对", children: <DigestTab runId={runId} /> },
              { key: "tool-calls", label: "工具调用", children: <ToolCallsTab runId={runId} /> },
              { key: "trace", label: "Trace", children: <TracePanel runId={runId} /> },
            ]}
          />
        </div>
      </div>
      </div>
      {preview.element}
    </div>
  );
}
