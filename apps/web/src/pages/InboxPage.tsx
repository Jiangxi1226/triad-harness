import { useEffect, useMemo, useState, type MouseEvent as ReactMouseEvent } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { Button, Descriptions, Drawer, Empty, Pagination, Segmented, Tooltip } from "antd";
import { CheckCircleOutlined, CopyOutlined, ExportOutlined, LinkOutlined, MessageOutlined, MinusCircleOutlined } from "@ant-design/icons";
import dayjs from "dayjs";
import { showApiError } from "../api/client";
import { useApprovalDetail, useApprovals, useDecideApproval, useRun } from "../api/queries";
import type { Approval, Decision } from "../api/types";
import { ApprovalCard, describeRequest, parseActionRequests } from "../components/ApprovalCard";
import { divider, useContextMenu, type MenuEntry } from "../components/ContextMenu";
import { ErrorState, PageHeader } from "../components/States";
import { ApprovalStatusTag, DecisionTag, RunStatusTag } from "../components/StatusTags";
import { useCan } from "../lib/can";
import { copyText } from "../lib/clipboard";
import { formatDateTime, relativeTime, truncate } from "../lib/format";
import { feedback } from "../lib/feedback";
import { DECISION_RESULT_LABEL } from "../lib/labels";

type TabKey = "pending" | "processed" | "closed";
const PAGE_SIZE = 30;

export function InboxPage() {
  const can = useCan();
  return <div className="page-body is-narrow">{can("approvals", "read") ? <Inbox /> : <ErrorState title="没有查看审批的权限" error={new Error("当前角色看不到审批收件箱")} />}</div>;
}

function expiryText(approval: Approval): string {
  if (!approval.expires_at) return "";
  const hours = dayjs(approval.expires_at).diff(dayjs(), "hour");
  if (hours <= 0) return "已到处理期限";
  if (hours < 6) return `将在 ${hours} 小时后过期`;
  return `处理期限 ${dayjs(approval.expires_at).format("M 月 D 日 HH:mm")}`;
}

function Inbox() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedId = searchParams.get("id");
  const runDeepLink = searchParams.get("run");
  const [tab, setTab] = useState<TabKey>("pending");
  const [page, setPage] = useState(1);
  const canDecide = useCan()("approvals", "decide");
  const contextMenu = useContextMenu();
  const decide = useDecideApproval();

  const pending = useApprovals({ status: "pending", page, pageSize: PAGE_SIZE }, tab === "pending");
  const approved = useApprovals({ status: "approved", page, pageSize: PAGE_SIZE }, tab === "processed");
  const rejected = useApprovals({ status: "rejected", page, pageSize: PAGE_SIZE }, tab === "processed");
  const expired = useApprovals({ status: "expired", page, pageSize: PAGE_SIZE }, tab === "closed");
  const cancelled = useApprovals({ status: "cancelled", page, pageSize: PAGE_SIZE }, tab === "closed");

  const rows = useMemo(() => {
    const all =
      tab === "pending"
        ? (pending.data?.approvals ?? [])
        : tab === "processed"
          ? [...(approved.data?.approvals ?? []), ...(rejected.data?.approvals ?? [])]
          : [...(expired.data?.approvals ?? []), ...(cancelled.data?.approvals ?? [])];
    return [...all].sort((a, b) => (b.created_at ?? "").localeCompare(a.created_at ?? ""));
  }, [tab, pending.data, approved.data, rejected.data, expired.data, cancelled.data]);
  const totals = {
    pending: pending.data?.total ?? 0,
    processed: (approved.data?.total ?? 0) + (rejected.data?.total ?? 0),
    closed: (expired.data?.total ?? 0) + (cancelled.data?.total ?? 0),
  };
  const loading = tab === "pending" ? pending.isLoading : tab === "processed" ? approved.isLoading || rejected.isLoading : expired.isLoading || cancelled.isLoading;

  const open = (approval: Approval) => setSearchParams({ id: approval.id }, { replace: true });
  const close = () => setSearchParams({}, { replace: true });
  const quick = async (approval: Approval, decision: Decision) => {
    try {
      await decide.mutateAsync({ approvalId: approval.id, runId: approval.run_id, decision, note: "" });
      feedback.success(DECISION_RESULT_LABEL[decision] ?? "已处理");
    } catch (error) {
      showApiError(error);
    }
  };

  const onRowMenu = (event: ReactMouseEvent, approval: Approval) => {
    const actionable = approval.status === "pending" && approval.run_status === "waiting_approval" && canDecide;
    const entries: Array<MenuEntry | { key: string }> = [
      { key: "open", label: "查看详情", icon: <ExportOutlined />, onClick: () => open(approval) },
      { key: "session", label: "打开关联会话", icon: <MessageOutlined />, onClick: () => navigate(`/chat?session=${approval.session_id}`) },
      { key: "run", label: "查看运行", icon: <LinkOutlined />, onClick: () => navigate(`/runs/${approval.run_id}`) },
      divider(),
      { key: "copy", label: "复制审批 ID", icon: <CopyOutlined />, onClick: () => void copyText(approval.id).then((ok) => (ok ? feedback.success("已复制") : feedback.error("复制失败"))) },
    ];
    if (actionable) {
      entries.push(divider(), { key: "approve", label: "批准", icon: <CheckCircleOutlined />, onClick: () => void quick(approval, "approve") });
      if (approval.allowed_decisions.includes("reject")) {
        entries.push({ key: "reject", label: "拒绝并结束运行", icon: <MinusCircleOutlined />, danger: true, onClick: () => void quick(approval, "reject") });
      }
    }
    contextMenu.open(event, entries);
  };

  return (
    <>
      <PageHeader
        title="审批收件箱"
        extra={
          <Segmented
            value={tab}
            onChange={(value) => {
              setTab(value as TabKey);
              setPage(1);
            }}
            options={[
              { value: "pending", label: `待处理 ${totals.pending}` },
              { value: "processed", label: `已处理 ${totals.processed}` },
              { value: "closed", label: `已关闭 ${totals.closed}` },
            ]}
          />
        }
      />
      <div className="row-list">
        {loading &&
          [0, 1, 2].map((index) => <div key={index} className="skeleton" style={{ height: 58, margin: 8 }} />)}
        {!loading && rows.length === 0 && (
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={tab === "pending" ? "没有待处理的审批" : tab === "processed" ? "没有已处理的审批" : "没有已关闭的审批"}
          />
        )}
        {rows.map((approval) => {
          const first = parseActionRequests(approval.summary)[0];
          const actionable = approval.status === "pending" && approval.run_status === "waiting_approval";
          const expiring = expiryText(approval);
          return (
            <div
              key={approval.id}
              className={`row-item ${selectedId === approval.id ? "is-selected" : ""}`}
              onClick={() => open(approval)}
              onContextMenu={(event) => onRowMenu(event, approval)}
              role="button"
              tabIndex={0}
              onKeyDown={(event) => event.key === "Enter" && open(approval)}
            >
              <ApprovalStatusTag status={approval.status} />
              <div className="row-item-main">
                <div className="row-item-title">
                  {first ? `${describeRequest(first)}${parseActionRequests(approval.summary).length > 1 ? ` 等 ${parseActionRequests(approval.summary).length} 项操作` : ""}` : approval.title}
                </div>
                <div className="row-item-sub">
                  会话「{approval.session_title ?? truncate(approval.session_id, 8)}」
                  {approval.status === "pending" ? ` · 发起于 ${relativeTime(approval.created_at)}` : approval.decision ? ` · ${DECISION_RESULT_LABEL[approval.decision] ?? ""}` : ""}
                </div>
              </div>
              <div className="row-item-side">
                {approval.status === "pending" && expiring && (
                  <span className="text-tertiary" style={{ fontSize: 12, color: expiring.includes("小时后") ? "var(--warning)" : undefined }}>
                    {expiring}
                  </span>
                )}
                <RunStatusTag status={approval.run_status} pulse={false} />
                {approval.status !== "pending" && <DecisionTag decision={approval.decision} />}
                {actionable && canDecide && (
                  <span className="row-item-actions" onClick={(event) => event.stopPropagation()}>
                    <Button size="small" type="primary" icon={<CheckCircleOutlined />} loading={decide.isPending} onClick={() => void quick(approval, "approve")}>
                      批准
                    </Button>
                    {approval.allowed_decisions.includes("reject") && (
                      <Tooltip title="拒绝会结束本次运行">
                        <Button size="small" danger icon={<MinusCircleOutlined />} loading={decide.isPending} onClick={() => void quick(approval, "reject")}>
                          拒绝
                        </Button>
                      </Tooltip>
                    )}
                  </span>
                )}
              </div>
            </div>
          );
        })}
      </div>
      {totals[tab] > PAGE_SIZE && (
        <div style={{ display: "flex", justifyContent: "flex-end", marginTop: 12 }}>
          <Pagination size="small" current={page} pageSize={PAGE_SIZE} total={totals[tab]} onChange={setPage} showSizeChanger={false} showTotal={(count) => `共 ${count} 条`} />
        </div>
      )}
      <Drawer title="审批详情" width={720} open={!!selectedId} onClose={close} destroyOnHidden>
        {selectedId && <ApprovalDetail approvalId={selectedId} onClose={close} />}
      </Drawer>
      {runDeepLink && !selectedId && (
        <RunDeepLink runId={runDeepLink} onFound={(approval) => setSearchParams({ id: approval.id }, { replace: true })} onMissing={() => setSearchParams({}, { replace: true })} />
      )}
      {contextMenu.element}
    </>
  );
}

/** 从运行详情跳转过来时，定位到该运行的待处理审批（没有则取第一条） */
function RunDeepLink({ runId, onFound, onMissing }: { runId: string; onFound: (approval: Approval) => void; onMissing: () => void }) {
  const run = useRun(runId);
  useEffect(() => {
    if (run.data) {
      const target = run.data.approvals.find((item) => item.status === "pending") ?? run.data.approvals[0];
      if (target) onFound(target);
      else onMissing();
    } else if (run.isError) {
      onMissing();
    }
  }, [run.data, run.isError, onFound, onMissing]);
  return null;
}

function ApprovalDetail({ approvalId, onClose }: { approvalId: string; onClose: () => void }) {
  const navigate = useNavigate();
  const detail = useApprovalDetail(approvalId);
  if (detail.isLoading) return <div className="skeleton" style={{ height: 320 }} />;
  if (detail.isError || !detail.data) return <ErrorState title="无法加载审批详情" error={detail.error} onRetry={() => void detail.refetch()} />;
  const { approval, run } = detail.data;
  const actionable = approval.status === "pending" && approval.run_status === "waiting_approval";
  return (
    <div className="anim-fade-in" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
        <Button icon={<MessageOutlined />} onClick={() => navigate(`/chat?session=${approval.session_id}`)}>
          打开会话{approval.session_title ? `「${truncate(approval.session_title, 16)}」` : ""}
        </Button>
        <Button icon={<LinkOutlined />} onClick={() => navigate(`/runs/${approval.run_id}`)}>
          查看运行
        </Button>
        <span style={{ flex: 1 }} />
        <Tooltip title="复制审批 ID">
          <Button icon={<CopyOutlined />} onClick={() => void copyText(approval.id).then((ok) => ok && feedback.success("已复制"))} aria-label="复制审批 ID" />
        </Tooltip>
      </div>
      {run && (
        <div className="notice-card">
          <div className="notice-card-body">
            <div style={{ whiteSpace: "pre-wrap", color: "var(--text-highlight)" }}>{truncate(run.input, 800)}</div>
          </div>
        </div>
      )}
      <ApprovalCard
        approval={approval}
        onDecided={() => {
          void detail.refetch();
          if (actionable) window.setTimeout(onClose, 800);
        }}
      />
      <Descriptions
        size="small"
        column={2}
        items={[
          { key: "created", label: "发起时间", children: formatDateTime(approval.created_at) },
          { key: "expires", label: "处理期限", children: approval.status === "pending" ? formatDateTime(approval.expires_at) : "-" },
          { key: "run-status", label: "运行状态", children: <RunStatusTag status={approval.run_status} pulse={false} /> },
          { key: "decided", label: "处理时间", children: approval.decided_at ? formatDateTime(approval.decided_at) : "-" },
          { key: "decision", label: "处理方式", children: approval.decision ? DECISION_RESULT_LABEL[approval.decision] ?? approval.decision : "-" },
          { key: "note", label: "备注", children: approval.note || "-", span: 2 },
        ]}
      />
    </div>
  );
}
