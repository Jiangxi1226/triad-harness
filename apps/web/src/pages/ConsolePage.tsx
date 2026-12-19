import { useMemo, useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Button, Segmented } from "antd";
import { ArrowRightOutlined, CheckCircleOutlined, ClockCircleOutlined, CodeOutlined, FileDoneOutlined, MessageOutlined, PlusOutlined, ThunderboltOutlined } from "@ant-design/icons";
import * as echarts from "echarts";
import ReactECharts from "echarts-for-react";
import { useApprovals, useOverview, useSessions, useUsage } from "../api/queries";
import type { Scope } from "../api/types";
import { ApprovalCard } from "../components/ApprovalCard";
import { ErrorState, PageHeader } from "../components/States";
import { RunStatusTag } from "../components/StatusTags";
import { useCan } from "../lib/can";
import { registerChartTheme, statusGroups } from "../lib/chart";
import { formatMoney, relativeTime } from "../lib/format";
import { runStatusLabel } from "../lib/labels";
import { useAuthStore } from "../stores/auth";
import { useUiStore } from "../stores/ui";
import { paletteOf } from "../theme/tokens";

const STATUS_TONE: Record<string, string> = { done: "success", error: "error", rejected: "error", expired: "error", cancelled: "neutral", waiting_approval: "warning", running: "accent", queued: "accent", paused: "accent" };

function greeting() {
  const hour = new Date().getHours();
  if (hour < 6) return "夜深了";
  if (hour < 12) return "早上好";
  if (hour < 14) return "中午好";
  if (hour < 18) return "下午好";
  return "晚上好";
}

export function ConsolePage() {
  const can = useCan();
  const navigate = useNavigate();
  const displayName = useAuthStore((state) => state.user?.display_name);
  const isAdmin = useAuthStore((state) => state.user?.role === "admin");
  // 首页默认只看自己的；管理员可以切到全部成员
  const [scope, setScope] = useState<Scope>("me");
  const overview = useOverview(30, scope, can("sessions", "read"));
  const usage = useUsage(30);
  const sessions = useSessions({ limit: 8, scope });
  const approvals = useApprovals({ status: "pending", page: 1, pageSize: 5 }, can("approvals", "read"));
  const mode = useUiStore((state) => state.resolvedTheme);
  const chartTheme = registerChartTheme(mode);
  const p = paletteOf(mode);
  const STATUS_GROUP = statusGroups(p);
  const showUsage = can("runs", "read");

  const data = overview.data;
  const days = data?.days ?? [];
  const labels = days.map((item) => item.day.slice(5));
  const trend = useMemo(() => {
    const groups: Record<string, number[]> = {};
    for (const group of Object.values(STATUS_GROUP)) groups[group.name] ??= [];
    return Object.entries(groups).map(([name], index, list) => ({
      name,
      type: "bar" as const,
      stack: "runs",
      barWidth: "46%",
      emphasis: { focus: "series" as const },
      // 只有最顶上一段做圆角，连接处保持直角，柱体连成一体不被割裂
      itemStyle: {
        color: Object.values(STATUS_GROUP).find((group) => group.name === name)?.color,
        borderRadius: index === list.length - 1 ? [7, 7, 0, 0] : 0,
      },
      data: days.map((item) =>
        Object.entries(item.by_status).filter(([status]) => STATUS_GROUP[status]?.name === name).reduce((sum, [, count]) => sum + count, 0),
      ),
    }));
  }, [days]);

  const distribution = useMemo(() => {
    const totals: Record<string, number> = {};
    for (const item of days) {
      for (const [status, count] of Object.entries(item.by_status)) {
        if (status in STATUS_TONE && !["running", "queued", "paused"].includes(status)) totals[status] = (totals[status] ?? 0) + count;
      }
    }
    return Object.entries(totals).map(([status, value]) => ({ name: runStatusLabel(status), value, itemStyle: { color: STATUS_GROUP[status]?.color } }));
  }, [days]);

  const totalRuns = days.reduce((sum, item) => sum + item.total, 0);
  const doneRuns = days.reduce((sum, item) => sum + (item.by_status.done ?? 0), 0);
  const pendingApprovals = data?.pending_approvals ?? 0;

  const trendOption = {
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
    legend: { bottom: 0 },
    grid: { left: 48, right: 16, top: 16, bottom: 44 },
    xAxis: { type: "category", data: labels, boundaryGap: true },
    yAxis: { type: "value", minInterval: 1, splitNumber: 4 },
    series: trend,
  };
  const distributionOption = {
    tooltip: { trigger: "item", formatter: "{b}：{c} 次（{d}%）" },
    legend: { bottom: 0 },
    series: [{ type: "pie", radius: ["52%", "74%"], center: ["50%", "44%"], avoidLabelOverlap: true, label: { show: false }, data: distribution }],
    graphic: distribution.length
      ? [
          { type: "text", left: "center", top: "38%", style: { text: String(totalRuns), fill: p.textHighlight, fontSize: 24, fontWeight: 700, textAlign: "center" } },
          { type: "text", left: "center", top: "50%", style: { text: "近 30 天运行", fill: p.text3, fontSize: 11, textAlign: "center" } },
        ]
    : [],
  };
  return (
    <div className="page-body is-narrow">
      <div className="page-stack">
      <PageHeader
        title={`${greeting()}，${displayName || "你好"}`}
        extra={
          <>
            {isAdmin && (
              <Segmented
                value={scope}
                onChange={(value) => setScope(value as Scope)}
                options={[{ value: "me", label: "我的" }, { value: "all", label: "全部成员" }]}
                aria-label="查看范围"
              />
            )}
            <Button icon={<MessageOutlined />} onClick={() => navigate("/chat")}>
              新对话
            </Button>
            <Button type="primary" icon={<PlusOutlined />} onClick={() => navigate("/chat?kind=task")}>
              新建任务
            </Button>
          </>
        }
      />
      {overview.isError && <ErrorState title="无法加载概览" error={overview.error} onRetry={() => void overview.refetch()} />}
      <div className="stat-grid anim-fade-up">
        <StatCard icon={<ThunderboltOutlined />} tone="accent" label="进行中的运行" value={data?.active_runs ?? 0} foot="含排队与等待确认" onClick={() => navigate("/chat")} />
        {can("approvals", "read") && (
          <StatCard icon={<ClockCircleOutlined />} tone="warning" label="等你确认" value={pendingApprovals} foot="确认后运行才会继续" onClick={() => navigate("/inbox")} highlight={pendingApprovals > 0} />
        )}
        <StatCard icon={<FileDoneOutlined />} tone="brand" label="近 30 天运行" value={totalRuns} foot={totalRuns ? `完成率 ${Math.round((doneRuns / totalRuns) * 100)}%` : "还没有运行"} onClick={() => navigate("/chat")} />
        {showUsage && (
          <StatCard
            icon={<CodeOutlined />}
            tone="purple"
            label="本月费用"
            value={formatMoney(usage.data?.month_cost_usd ?? 0)}
            foot={usage.data?.budget ? `预算剩余 ${formatMoney(usage.data.remaining_usd)}` : usage.data ? `我的近 30 天 ${formatMoney(usage.data.cost_usd)}` : "-"}
            onClick={() => navigate("/usage")}
          />
        )}
      </div>

      <div className="grid-2">
        <section className="panel anim-fade-up" style={{ animationDelay: "40ms" }}>
          <div className="panel-head">
            <span className="panel-head-title">运行趋势</span>
          </div>
          <div className="panel-body">
            {days.length === 0 && overview.isSuccess ? <div className="empty-state is-compact"><div className="empty-state-title">近 30 天还没有运行</div></div> : <ReactECharts echarts={echarts} option={trendOption} theme={chartTheme} style={{ height: 280 }} notMerge />}
          </div>
        </section>
        <section className="panel anim-fade-up" style={{ animationDelay: "80ms" }}>
          <div className="panel-head">
            <span className="panel-head-title">结束状态分布</span>
          </div>
          <div className="panel-body">
            {distribution.length === 0 ? <div className="empty-state is-compact"><div className="empty-state-title">暂无数据</div></div> : <ReactECharts echarts={echarts} option={distributionOption} theme={chartTheme} style={{ height: 280 }} notMerge />}
          </div>
        </section>
      </div>

      <div className="grid-2">
        <section className="panel anim-fade-up" style={{ animationDelay: "120ms" }}>
          <div className="panel-head">
            <span className="panel-head-title">最近的会话</span>
            <Link to="/chat" className="text-secondary" style={{ fontSize: 12 }}>
              查看全部 <ArrowRightOutlined />
            </Link>
          </div>
          <div>
            {sessions.isLoading && <div className="skeleton" style={{ height: 48, margin: 12 }} />}
            {(sessions.data?.sessions ?? []).length === 0 && sessions.isSuccess && (
              <div className="empty-state is-compact">
                <div className="empty-state-title">还没有会话</div>
              </div>
            )}
            {(sessions.data?.sessions ?? []).map((session) => (
              <div key={session.id} className={`row-item ${session.kind === "chat" ? "" : "is-task"}`} style={{ animation: "none" }} onClick={() => navigate(`/chat?session=${session.id}`)} role="button" tabIndex={0}>
                <span className={`session-item-icon ${session.kind === "chat" ? "" : "is-task"}`}>{session.kind === "chat" ? <MessageOutlined /> : <CodeOutlined />}</span>
                <div className="row-item-main">
                  <div className="row-item-title">
                    {session.title}
                    {session.kind !== "chat" && <span className="session-item-kind is-task">任务</span>}
                  </div>
                  <div className="row-item-sub">
                    {session.run_count ?? 0} 次运行 · {relativeTime(session.updated_at)}
                  </div>
                </div>
                <div className="row-item-side">
                  <RunStatusTag status={session.last_status} pulse={false} />
                </div>
              </div>
            ))}
          </div>
        </section>
        <section className="panel anim-fade-up" style={{ animationDelay: "160ms" }}>
          <div className="panel-head">
            <span className="panel-head-title">等你确认</span>
            {can("approvals", "read") && (
              <Link to="/inbox" className="text-secondary" style={{ fontSize: 12 }}>
                进入收件箱 <ArrowRightOutlined />
              </Link>
            )}
          </div>
          <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {!can("approvals", "read") && <div className="text-tertiary">当前角色看不到审批</div>}
            {(approvals.data?.approvals ?? []).length === 0 && can("approvals", "read") && (
              <div className="empty-state is-compact">
                <div className="empty-state-icon">
                  <CheckCircleOutlined />
                </div>
                <div className="empty-state-title">没有待处理的审批</div>
              </div>
            )}
            {(approvals.data?.approvals ?? []).map((approval) => (
              <ApprovalCard key={approval.id} approval={approval} compact />
            ))}
          </div>
        </section>
      </div>
      </div>
    </div>
  );
}

function StatCard({ icon, tone, label, value, foot, onClick, highlight }: { icon: ReactNode; tone: string; label: string; value: number | string; foot: string; onClick: () => void; highlight?: boolean }) {
  const colors: Record<string, string> = { accent: "var(--accent)", warning: "var(--warning)", brand: "var(--brand)", purple: "var(--purple)" };
  return (
    <div className={`stat-card ${highlight ? "is-highlight" : ""}`} role="button" tabIndex={0} onClick={onClick} onKeyDown={(event) => event.key === "Enter" && onClick()}>
      <div className="stat-card-label" style={{ display: "flex", alignItems: "center", gap: 8 }}>
        <span style={{ color: highlight ? colors[tone] : "var(--text-2)", fontSize: 14 }}>{icon}</span>
        {label}
      </div>
      <div className="stat-card-value">{value}</div>
      <div className="stat-card-foot">{foot}</div>
    </div>
  );
}
