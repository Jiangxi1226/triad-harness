import { useState, type MouseEvent as ReactMouseEvent } from "react";
import { Button, Empty, Table, Tooltip } from "antd";
import type { ColumnsType } from "antd/es/table";
import { CheckCircleFilled, CloseCircleFilled, CopyOutlined, DownloadOutlined, EyeOutlined, FileExcelOutlined, FileImageOutlined, FileOutlined, FilePdfOutlined, FilePptOutlined, FileTextOutlined, FileWordOutlined, FileZipOutlined, ReloadOutlined } from "@ant-design/icons";
import { Link } from "react-router-dom";
import dayjs from "dayjs";
import { useRun, useRunDigest, useSessionArtifacts, useToolCalls } from "../api/queries";
import type { Artifact, Approval, RunEvent, ToolCall } from "../api/types";
import { copyText } from "../lib/clipboard";
import { toPrettyJson } from "../lib/code";
import { formatBytes, formatDurationMs, formatNumber, relativeTime, shortHash } from "../lib/format";
import { feedback } from "../lib/feedback";
import { TOOL_CALL_STATUS_LABEL, TOOL_LABEL } from "../lib/labels";
import { FILE_KIND_LABEL, downloadArtifact, fileKind } from "../lib/artifacts";
import { ApprovalCard } from "./ApprovalCard";
import { divider, useContextMenu, type MenuEntry } from "./ContextMenu";
import { ErrorState } from "./States";
import { Chip, Pill } from "./Tone";

const copy = (text: string, message: string) => void copyText(text).then((ok) => (ok ? feedback.success(message) : feedback.error("复制失败")));

export function artifactMenu(artifact: Artifact, onPreview: (artifact: Artifact) => void): Array<MenuEntry | { key: string }> {
  return [
    { key: "preview", label: "预览", icon: <EyeOutlined />, onClick: () => onPreview(artifact) },
    { key: "download", label: "下载（自动校验 SHA256）", icon: <DownloadOutlined />, onClick: () => void downloadArtifact(artifact) },
    divider(),
    { key: "copy-name", label: "复制文件名", icon: <CopyOutlined />, onClick: () => copy(artifact.name, "已复制文件名") },
    { key: "copy-sha", label: "复制 SHA256", icon: <CopyOutlined />, onClick: () => copy(artifact.sha256, "已复制 SHA256") },
  ];
}

const FILE_ICON: Record<string, typeof FileOutlined> = {
  image: FileImageOutlined,
  sheet: FileExcelOutlined,
  doc: FileWordOutlined,
  slides: FilePptOutlined,
  pdf: FilePdfOutlined,
  archive: FileZipOutlined,
  text: FileTextOutlined,
};

interface FileTableProps {
  artifacts: Artifact[];
  loading: boolean;
  onPreview: (artifact: Artifact) => void;
  emptyText: string;
  /** 列表上方的一句说明 */
  note?: string;
}

/** 文件列表：窄面板和独立页面都用它，一行一个文件，右键有菜单 */
export function FileTable({ artifacts, loading, onPreview, emptyText, note }: FileTableProps) {
  const contextMenu = useContextMenu();
  const [downloading, setDownloading] = useState(false);

  const downloadAll = async () => {
    setDownloading(true);
    try {
      for (const artifact of artifacts) {
        await downloadArtifact(artifact);
        await new Promise((resolve) => window.setTimeout(resolve, 250));
      }
    } finally {
      setDownloading(false);
    }
  };

  return (
    <div>
      <div className="file-list-head">
        <span className="text-secondary truncate" style={{ flex: 1, fontSize: 12 }}>
          {artifacts.length ? `共 ${artifacts.length} 个文件，下载时自动核对 SHA256` : emptyText}
        </span>
        {artifacts.length > 1 && (
          <Button size="small" icon={<DownloadOutlined />} loading={downloading} onClick={() => void downloadAll()}>
            全部下载
          </Button>
        )}
      </div>
      {note && artifacts.length > 0 && <div className="text-tertiary" style={{ fontSize: 12, margin: "-4px 0 6px" }}>{note}</div>}
      {loading && <div className="skeleton" style={{ height: 34, margin: "4px 0" }} />}
      {!loading && artifacts.length === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={emptyText} />}
      <div className="file-list">
        {artifacts.map((artifact) => {
          const kind = fileKind(artifact.name);
          const Icon = FILE_ICON[kind] ?? FileOutlined;
          return (
            <div
              key={artifact.id}
              className="file-row"
              role="button"
              tabIndex={0}
              onClick={() => onPreview(artifact)}
              onKeyDown={(event) => event.key === "Enter" && onPreview(artifact)}
              onContextMenu={(event: ReactMouseEvent) => contextMenu.open(event, artifactMenu(artifact, onPreview))}
            >
              <Icon style={{ color: "var(--text-3)" }} />
              <span className="file-row-name truncate" title={artifact.name}>
                {artifact.name}
              </span>
              {artifact.change && (
                <Chip tone={artifact.change === "added" ? "success" : "info"}>
                  {artifact.change === "added" ? "新增" : "更新"}
                </Chip>
              )}
              <span className="file-row-meta">{FILE_KIND_LABEL[kind]}</span>
              <span className="file-row-meta mono">{formatBytes(artifact.size)}</span>
              <span className="file-row-meta" title={artifact.created_at ?? ""}>
                {relativeTime(artifact.created_at)}
              </span>
              <span className="file-row-actions" onClick={(event) => event.stopPropagation()}>
                <Tooltip title="预览">
                  <Button type="text" size="small" icon={<EyeOutlined />} onClick={() => onPreview(artifact)} aria-label="预览" />
                </Tooltip>
                <Tooltip title="下载">
                  <Button type="text" size="small" icon={<DownloadOutlined />} onClick={() => void downloadArtifact(artifact)} aria-label="下载" />
                </Tooltip>
              </span>
            </div>
          );
        })}
      </div>
      {contextMenu.element}
    </div>
  );
}

/** 某一次运行新增或更新的文件 */
export function ArtifactsTab({ runId, onPreview }: { runId: string; onPreview: (artifact: Artifact) => void }) {
  const runQuery = useRun(runId);
  const artifacts = runQuery.data?.artifacts ?? [];
  return (
    <FileTable
      artifacts={artifacts}
      loading={runQuery.isLoading}
      onPreview={onPreview}
      emptyText="这一轮没有新增或更新的文件"
      note={artifacts.length ? "每轮只归档这一轮新增或更新的文件，之前轮次未变化的文件不重复列出" : undefined}
    />
  );
}

/** 会话工作区里现存的文件：各轮从新到旧合并后的最新一份 */
export function SessionFilesTab({ sessionId, onPreview }: { sessionId: string; onPreview: (artifact: Artifact) => void }) {
  const query = useSessionArtifacts(sessionId);
  if (query.isError) return <ErrorState compact title="无法加载会话文件" error={query.error} onRetry={() => void query.refetch()} />;
  const files = query.data?.files ?? [];
  return (
    <FileTable
      artifacts={files}
      loading={query.isLoading}
      onPreview={onPreview}
      emptyText="运行完成后，生成的文件会出现在这里"
      note={files.length ? "会话工作区里现存的全部文件；「新增」「更新」指最近一次改动它的那一轮" : undefined}
    />
  );
}

export function ApprovalsTab({ runId, runStatus }: { runId: string; runStatus: string | null }) {
  const runQuery = useRun(runId);
  const approvals = runQuery.data?.approvals ?? [];
  if (!approvals.length) return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="这次运行没有需要确认的操作" />;
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      {approvals.map((approval) => (
        <ApprovalCard key={approval.id} approval={{ ...approval, run_status: approval.run_status ?? (runStatus as Approval["run_status"]) }} />
      ))}
    </div>
  );
}

export function DigestTab({ runId }: { runId: string }) {
  const digest = useRunDigest(runId);
  if (digest.isLoading) return <div className="skeleton" style={{ height: 140 }} />;
  if (digest.isError || !digest.data) return <ErrorState title="无法核对摘要" error={digest.error} onRetry={() => void digest.refetch()} />;
  const data = digest.data;
  const artifactOk = !!data.artifact_digest && data.artifact_digest === data.artifact_digest_recomputed;
  const eventOk = !!data.event_digest && data.event_digest === data.event_digest_recomputed;
  const rows = [
    { key: "artifact", label: "生成的文件", ok: artifactOk, recorded: data.artifact_digest, recomputed: data.artifact_digest_recomputed, count: data.artifact_count },
    { key: "event", label: "执行记录", ok: eventOk, recorded: data.event_digest, recomputed: data.event_digest_recomputed, count: data.event_count },
  ];
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div className={`notice-card ${artifactOk && eventOk ? "is-success" : "is-error"}`}>
        <div className="notice-card-body">
          <div className="notice-card-title">{artifactOk && eventOk ? "内容完整，与落库时的摘要一致" : "存在摘要不一致，内容可能被改动"}</div>
        </div>
        <Button size="small" icon={<ReloadOutlined />} loading={digest.isFetching} onClick={() => void digest.refetch()}>
          重新核对
        </Button>
      </div>
      {rows.map((row) => (
        <div key={row.key} className="action-request">
          <div className="action-request-head">
            {row.ok ? <CheckCircleFilled style={{ color: "var(--success)" }} /> : <CloseCircleFilled style={{ color: "var(--error)" }} />}
            <span style={{ fontWeight: 600 }}>{row.label}</span>
            <span className="text-tertiary">{formatNumber(row.count)} 条</span>
            <span style={{ flex: 1 }} />
            <Tooltip title="复制记录的摘要">
              <Button type="text" size="small" icon={<CopyOutlined />} onClick={() => copy(row.recorded ?? "", "已复制摘要")} aria-label="复制摘要" />
            </Tooltip>
          </div>
          <div className="action-request-body mono" style={{ wordBreak: "break-all", color: "var(--text-2)", fontSize: 11.5 }}>
            记录：{row.recorded ?? "-"}
            <br />
            复算：{row.recomputed ?? "-"}
          </div>
        </div>
      ))}
    </div>
  );
}

const TOOL_COLUMNS: ColumnsType<ToolCall> = [
  { title: "时间", dataIndex: "ts", width: 150, render: (ts: string | null) => (ts ? dayjs(ts).format("MM-DD HH:mm:ss") : "-") },
  {
    title: "工具",
    dataIndex: "tool",
    render: (tool: string) => (
      <span>
        {TOOL_LABEL[tool] ?? tool}
        <span className="mono" style={{ marginLeft: 6, color: "var(--text-3)", fontSize: 11 }}>
          {tool}
        </span>
      </span>
    ),
  },
  {
    title: "结果",
    dataIndex: "status",
    width: 80,
    render: (status: string) => <Chip tone={status === "ok" ? "success" : status === "error" ? "error" : "neutral"}>{TOOL_CALL_STATUS_LABEL[status] ?? status}</Chip>,
  },
  { title: "耗时", dataIndex: "duration_ms", width: 90, render: formatDurationMs },
  { title: "返回大小", dataIndex: "result_size", width: 90, render: formatBytes },
  {
    title: "运行",
    dataIndex: "run_id",
    width: 110,
    render: (runId: string | null) => (runId ? <Link to={`/runs/${runId}`}>{shortHash(runId, 8)}</Link> : "-"),
  },
];

/** 工具调用记录表。owners 给了就多一列「发起人」（管理员看全部成员的记录时用） */
export function ToolCallsTable({ toolCalls, loading, emptyText = "还没有工具调用记录", owners }: { toolCalls: ToolCall[] | undefined; loading: boolean; emptyText?: string; owners?: Map<string, string> }) {
  const contextMenu = useContextMenu();
  const columns: ColumnsType<ToolCall> = owners
    ? [
        ...TOOL_COLUMNS.slice(0, 1),
        {
          title: "发起人",
          dataIndex: "owner_id",
          width: 110,
          render: (ownerId: string | null) => (ownerId ? owners.get(ownerId) ?? "其他成员" : "-"),
        },
        ...TOOL_COLUMNS.slice(1),
      ]
    : TOOL_COLUMNS;
  return (
    <>
      <Table
        rowKey="id"
        size="small"
        loading={loading}
        dataSource={toolCalls}
        columns={columns}
        scroll={{ x: 620 }}
        pagination={{ pageSize: 20, size: "small", hideOnSinglePage: true }}
        locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={emptyText} /> }}
        expandable={{ expandedRowRender: (record) => <pre className="mono" style={{ margin: 0, padding: 10, whiteSpace: "pre-wrap" }}>{toPrettyJson(record.args)}</pre> }}
        onRow={(record) => ({
          onContextMenu: (event: ReactMouseEvent) =>
            contextMenu.open(event, [
              { key: "copy", label: "复制参数 JSON", icon: <CopyOutlined />, onClick: () => copy(toPrettyJson(record.args), "已复制参数") },
              { key: "copy-row", label: "复制整条记录", icon: <CopyOutlined />, onClick: () => copy(toPrettyJson(record), "已复制记录") },
            ]),
        })}
      />
      {contextMenu.element}
    </>
  );
}

export function ToolCallsTab({ runId }: { runId: string }) {
  const query = useToolCalls(runId);
  if (query.error) return <ErrorState compact title="无法加载工具调用" error={query.error} onRetry={() => void query.refetch()} />;
  return <ToolCallsTable toolCalls={query.data?.tool_calls} loading={query.isLoading} />;
}

export function EventSummary({ events }: { events: RunEvent[] }) {
  const tools = events.filter((event) => event.kind === "tool_call").length;
  const errors = events.filter((event) => event.kind === "error").length;
  return (
    <span style={{ display: "inline-flex", gap: 8 }}>
      <Pill tone="info" dot={false}>
        工具 {tools}
      </Pill>
      {errors > 0 && (
        <Pill tone="error" dot={false}>
          错误 {errors}
        </Pill>
      )}
    </span>
  );
}
