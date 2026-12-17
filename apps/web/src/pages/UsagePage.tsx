import { useEffect, useMemo, useState, type CSSProperties } from "react";
import { Button, Empty, Form, Input, InputNumber, Modal, Progress, Segmented, Select, Switch, Table, Tag } from "antd";
import { EditOutlined, ReloadOutlined, SearchOutlined } from "@ant-design/icons";
import * as echarts from "echarts";
import ReactECharts from "echarts-for-react";
import { showApiError } from "../api/client";
import { useBudget, useMembers, useModels, useToolCalls, useUpdateBudget, useUsage } from "../api/queries";
import type { Budget, Scope, UsageModelRow } from "../api/types";
import { ToolCallsTable } from "../components/RunTabs";
import { ErrorState, PageHeader } from "../components/States";
import { useCan } from "../lib/can";
import { registerChartTheme } from "../lib/chart";
import { formatMoney, formatNumber, formatTokens } from "../lib/format";
import { feedback } from "../lib/feedback";
import { useUiStore } from "../stores/ui";
import { paletteOf } from "../theme/tokens";

const DAY_OPTIONS = [
  { value: 7, label: "近 7 天" },
  { value: 30, label: "近 30 天" },
  { value: 90, label: "近 90 天" },
];

type Granularity = "day" | "week" | "month";
const GRANULARITY_OPTIONS = [
  { value: "day", label: "按日" },
  { value: "week", label: "按周" },
  { value: "month", label: "按月" },
];
const GRANULARITY_LABEL: Record<Granularity, string> = { day: "日", week: "周", month: "月" };
/** 模型排名默认显示前几名，其余的合并成「其他」 */
const DEFAULT_MODEL_ROWS = 8;

/** 把某一天归到所在的周（周一为一周开始）或月 */
function bucketKey(day: string, granularity: Granularity): string {
  if (granularity === "day") return day;
  if (granularity === "month") return day.slice(0, 7);
  const date = new Date(`${day}T00:00:00`);
  date.setDate(date.getDate() - ((date.getDay() + 6) % 7));
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const dateOfMonth = String(date.getDate()).padStart(2, "0");
  return `${date.getFullYear()}-${month}-${dateOfMonth}`;
}

function bucketLabel(key: string, granularity: Granularity): string {
  if (granularity === "day") return key.slice(5);
  if (granularity === "week") return `${key.slice(5)} 起`;
  return key;
}

function ScopeToggle({ value, onChange }: { value: Scope; onChange: (scope: Scope) => void }) {
  return <Segmented value={value} onChange={(next) => onChange(next as Scope)} options={[{ value: "me", label: "我的" }, { value: "all", label: "全部成员" }]} aria-label="统计范围" />;
}

/** 费用与用量：每个账号默认只看自己的；审批人可以看整个组织的用量，管理员还能看全部成员的工具调用 */
export function UsagePage() {
  const can = useCan();
  if (!can("runs", "read")) return <div className="page-body"><ErrorState title="没有查看用量的权限" error={new Error("当前角色看不到费用与用量")} /></div>;
  return <Usage />;
}

function Usage() {
  const can = useCan();
  const canSeeAllUsage = can("usage", "read");
  const canSeeAllTools = can("admin", "read");
  const canManage = can("budget", "manage");
  const [days, setDays] = useState(30);
  const [scope, setScope] = useState<Scope>("me");
  const [granularity, setGranularity] = useState<Granularity>("day");
  const [selectedModels, setSelectedModels] = useState<string[]>([]);
  const usage = useUsage(days, scope);
  const budgetQuery = useBudget(can("budget", "read"));
  const models = useModels();
  const mode = useUiStore((state) => state.resolvedTheme);
  const chartTheme = registerChartTheme(mode);
  const p = paletteOf(mode);
  const data = usage.data;

  // 切换范围或时间区间后，之前选的模型可能已经没有用量，回到默认的前几名
  useEffect(() => setSelectedModels([]), [scope, days]);

  const chart = useMemo(() => {
    if (!data) return null;
    const modelTotals = new Map<string, number>();
    const buckets = new Map<string, { prompt: number; completion: number; cost: number }>();
    for (const day of data.by_day) {
      for (const [model, tokens] of Object.entries(day.models)) modelTotals.set(model, (modelTotals.get(model) ?? 0) + tokens);
      const key = bucketKey(day.day, granularity);
      const bucket = buckets.get(key) ?? { prompt: 0, completion: 0, cost: 0 };
      bucket.prompt += day.prompt_tokens;
      bucket.completion += day.completion_tokens;
      bucket.cost += day.cost_usd;
      buckets.set(key, bucket);
    }
    const ordered = Array.from(buckets, ([key, value]) => ({ key, ...value })).sort((a, b) => a.key.localeCompare(b.key));
    return {
      dates: ordered.map((bucket) => bucketLabel(bucket.key, granularity)),
      prompt: ordered.map((bucket) => bucket.prompt),
      completion: ordered.map((bucket) => bucket.completion),
      cost: ordered.map((bucket) => Number(bucket.cost.toFixed(6))),
      models: Array.from(modelTotals, ([name, value]) => ({ name, value })).sort((a, b) => b.value - a.value),
    };
  }, [data, granularity]);

  const modelRows = useMemo(() => {
    const all = chart?.models ?? [];
    const picked = selectedModels.filter((name) => all.some((model) => model.name === name));
    if (picked.length) {
      return all.filter((model) => picked.includes(model.name)).map((model) => ({ ...model, other: false }));
    }
    const top = all.slice(0, DEFAULT_MODEL_ROWS).map((model) => ({ ...model, other: false }));
    const rest = all.slice(DEFAULT_MODEL_ROWS);
    if (rest.length) {
      top.push({ name: `其他 ${rest.length} 个模型`, value: rest.reduce((sum, model) => sum + model.value, 0), other: true });
    }
    return top;
  }, [chart, selectedModels]);

  if (usage.isLoading && !data) return <div className="page-body"><div className="skeleton" style={{ height: 140 }} /></div>;
  if (usage.isError || !data || !chart) {
    return (
      <div className="page-body">
        <ErrorState title="无法加载用量" error={usage.error ?? new Error("没有数据")} onRetry={() => void usage.refetch()} />
      </div>
    );
  }

  const tokenOption = {
    tooltip: { trigger: "axis", valueFormatter: (value: number) => `${formatNumber(value)} token` },
    legend: { bottom: 0 },
    grid: { left: 64, right: 16, top: 16, bottom: 44 },
    xAxis: { type: "category", data: chart.dates },
    yAxis: { type: "value", axisLabel: { formatter: (value: number) => formatTokens(value) } },
    series: [
      {
        name: "输入 token",
        type: "bar",
        stack: "tokens",
        barWidth: "52%",
        data: chart.prompt,
        itemStyle: { color: p.chart[0], borderRadius: 0 },
      },
      {
        name: "输出 token",
        type: "bar",
        stack: "tokens",
        barWidth: "52%",
        data: chart.completion,
        itemStyle: { color: p.chart[2], borderRadius: [8, 8, 0, 0] },
      },
    ],
  };
  const costOption = {
    tooltip: { trigger: "axis", valueFormatter: (value: number) => formatMoney(value) },
    grid: { left: 64, right: 16, top: 16, bottom: 24 },
    xAxis: { type: "category", data: chart.dates, boundaryGap: false },
    yAxis: { type: "value", axisLabel: { formatter: (value: number) => formatMoney(value) }, splitNumber: 4 },
    series: [
      {
        name: "费用",
        type: "line",
        smooth: true,
        data: chart.cost,
        areaStyle: { color: p.accentSoft },
        itemStyle: { color: p.accent },
      },
    ],
  };
  const modelTotal = modelRows.reduce((sum, row) => sum + row.value, 0);
  const modelOption = {
    tooltip: {
      trigger: "item",
      formatter: (params: { name: string; value: number }) =>
        `${params.name}：${formatNumber(params.value)} token（${modelTotal ? ((params.value / modelTotal) * 100).toFixed(1) : "0.0"}%）`,
    },
    grid: { left: 8, right: 70, top: 8, bottom: 8, containLabel: true },
    xAxis: { type: "value", axisLabel: { formatter: (value: number) => formatTokens(value) } },
    yAxis: {
      type: "category",
      data: modelRows.map((row) => row.name),
      inverse: true,
      axisTick: { show: false },
      axisLabel: { width: 130, overflow: "truncate", fontSize: 11 },
    },
    series: [
      {
        type: "bar",
        barMaxWidth: 22,
        data: modelRows.map((row, index) => ({
          value: row.value,
          itemStyle: {
            color: row.other ? p.text3 : p.chart[index % p.chart.length],
            borderRadius: [0, 6, 6, 0],
          },
        })),
        label: { show: true, position: "right", color: p.text2, fontSize: 11, formatter: (params: { value: number }) => formatTokens(params.value) },
      },
    ],
  };
  const modelHeight = Math.max(240, modelRows.length * 34 + 40);
  const budget = budgetQuery.data?.budget;
  const spent = budget?.spent_usd ?? data.month_cost_usd;
  const percent = budget ? Math.min(100, Math.round((spent / Math.max(budget.monthly_limit_usd, 0.000001)) * 100)) : 0;
  const showBudget = !!budget || canManage;
  const mine = scope === "me";

  return (
    <div className="page-body is-narrow">
      <div className="page-stack">
        <PageHeader
          title="费用与用量"
          extra={
            <>
              {canSeeAllUsage && <ScopeToggle value={scope} onChange={setScope} />}
              <Segmented value={days} onChange={(value) => setDays(Number(value))} options={DAY_OPTIONS} aria-label="统计天数" />
              <Segmented value={granularity} onChange={(value) => setGranularity(value as Granularity)} options={GRANULARITY_OPTIONS} aria-label="统计粒度" />
            </>
          }
        />
        <div className="stat-grid anim-fade-up">
          <Stat tone="#2563eb" label="请求数" value={formatNumber(data.requests)} foot={`${days} 天内${mine ? " · 我发起的" : " · 全部成员"}`} />
          <Stat tone="#14b8a6" label="总 token" value={formatTokens(data.total_tokens)} foot="输入 + 输出" />
          <Stat tone="#f59e0b" label={mine ? "我的费用" : "期间费用"} value={formatMoney(data.cost_usd)} foot={`${chart.dates[0] ?? ""} 至 ${chart.dates[chart.dates.length - 1] ?? ""}`} />
          <Stat
            tone="#8b5cf6"
            label="本月费用"
            value={formatMoney(data.month_cost_usd)}
            foot={budget ? `全部成员 · 预算 ${formatMoney(budget.monthly_limit_usd)}，剩余 ${formatMoney(data.remaining_usd)}` : "全部成员合计"}
            highlight={!!budget && percent >= 80}
          />
        </div>
        <div className="grid-2">
          <section className="panel anim-fade-up">
            <div className="panel-head">
              <span className="panel-head-title">按{GRANULARITY_LABEL[granularity]} token</span>
              <span className="panel-head-desc">
                输入 {formatTokens(data.by_day.reduce((s, d) => s + d.prompt_tokens, 0))} · 输出 {formatTokens(data.by_day.reduce((s, d) => s + d.completion_tokens, 0))}
              </span>
            </div>
            <div className="panel-body">
              <ReactECharts echarts={echarts} option={tokenOption} theme={chartTheme} style={{ height: 280 }} notMerge />
            </div>
          </section>
          <section className="panel anim-fade-up" style={{ animationDelay: "40ms" }}>
            <div className="panel-head">
              <span className="panel-head-title">按{GRANULARITY_LABEL[granularity]}费用</span>
              <Button size="small" type="text" icon={<ReloadOutlined />} loading={usage.isFetching} onClick={() => void usage.refetch()} aria-label="刷新" />
            </div>
            <div className="panel-body">
              <ReactECharts echarts={echarts} option={costOption} theme={chartTheme} style={{ height: 280 }} notMerge />
            </div>
          </section>
        </div>
        <div className="grid-2">
          <section className="panel anim-fade-up" style={{ animationDelay: "80ms" }}>
            <div className="panel-head">
              <span className="panel-head-title">按模型统计</span>
              <Select
                mode="multiple"
                allowClear
                size="small"
                className="usage-model-select"
                value={selectedModels}
                onChange={setSelectedModels}
                options={chart.models.map((model) => ({ value: model.name, label: model.name }))}
                placeholder={`选择模型（默认前 ${DEFAULT_MODEL_ROWS}）`}
                maxTagCount="responsive"
                aria-label="选择要查看的模型"
              />
            </div>
            <div className="panel-body">
              {modelRows.length ? <ReactECharts echarts={echarts} option={modelOption} theme={chartTheme} style={{ height: modelHeight }} notMerge /> : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无模型用量" />}
            </div>
          </section>
          {showBudget && <BudgetCard budget={budget} remainingUsd={data.remaining_usd} percent={percent} spent={spent} canManage={canManage} />}
        </div>
        <ModelUsagePanel
          rows={data.by_model ?? []}
          unattributed={data.unattributed}
          platformModel={models.data?.platform.model}
          platformLabel={models.data?.platform.label}
          totalTokens={data.total_tokens}
          canSeeAll={!mine}
        />
        <ToolCallsPanel canSeeAll={canSeeAllTools} />
      </div>
    </div>
  );
}

function ModelUsagePanel({ rows, unattributed, platformModel, totalTokens }: {
  rows: UsageModelRow[];
  unattributed: { requests: number; tokens: number } | undefined;
  platformModel: string | undefined;
  platformLabel: string | undefined;
  totalTokens: number;
  canSeeAll: boolean;
}) {
  const orphanTokens = unattributed?.tokens ?? 0;
  const columns = [
    {
      title: "模型",
      dataIndex: "model",
      key: "model",
      render: (model: string, row: UsageModelRow) => (
        <span style={{ display: "inline-flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
          <span className="mono" style={{ fontSize: 12 }}>{model}</span>
          {platformModel === model && <Tag color="blue">平台默认</Tag>}
          {row.orphan_requests > 0 && <Tag color="orange">含历史记录</Tag>}
        </span>
      ),
    },
    { title: "请求数", dataIndex: "requests", key: "requests", width: 90, align: "right" as const, render: (value: number) => formatNumber(value) },
    {
      title: "token",
      dataIndex: "tokens",
      key: "tokens",
      width: 130,
      align: "right" as const,
      render: (value: number) => (
        <span>
          {formatTokens(value)}
          <span className="text-tertiary" style={{ marginLeft: 6, fontSize: 11 }}>
            {totalTokens ? `${((value / totalTokens) * 100).toFixed(1)}%` : "0%"}
          </span>
        </span>
      ),
    },
    { title: "费用", dataIndex: "cost_usd", key: "cost_usd", width: 100, align: "right" as const, render: (value: number) => formatMoney(value) },
  ];
  return (
    <section className="panel anim-fade-up" style={{ animationDelay: "140ms" }}>
      <div className="panel-head">
        <span className="panel-head-title">按模型用量明细</span>
      </div>
      <div className="panel-body" style={{ display: "grid", gap: 12 }}>
        {orphanTokens > 0 && (
          <div className="usage-note">
            <div>
              其中 {formatNumber(unattributed?.requests ?? 0)} 条请求（{formatTokens(orphanTokens)} token）来自已删除的历史运行或导入的评测数据。
            </div>
          </div>
        )}
        <Table<UsageModelRow>
          size="small"
          rowKey="model"
          pagination={false}
          dataSource={rows}
          columns={columns}
          locale={{ emptyText: "这段时间还没有模型用量" }}
        />
      </div>
    </section>
  );
}

function Stat({ label, value, foot, highlight, tone }: { label: string; value: string; foot: string; highlight?: boolean; tone?: string }) {
  return (
    <div
      className={`stat-card ${highlight ? "is-highlight" : ""}`}
      style={tone ? ({ "--stat-tone": tone } as CSSProperties) : undefined}
    >
      <div className="stat-card-label">{label}</div>
      <div className="stat-card-value">{value}</div>
      <div className="stat-card-foot">{foot}</div>
    </div>
  );
}

function BudgetCard({ budget, remainingUsd, percent, spent, canManage }: { budget: Budget | null | undefined; remainingUsd: number | null; percent: number; spent: number; canManage: boolean }) {
  const updateBudget = useUpdateBudget();
  const [editing, setEditing] = useState(false);
  const [form] = Form.useForm<Budget>();
  const color = percent >= 100 ? "var(--error)" : percent >= 80 ? "var(--warning)" : "var(--brand)";

  const submit = async (values: Budget) => {
    try {
      await updateBudget.mutateAsync({ monthly_limit_usd: values.monthly_limit_usd, hard_stop: values.hard_stop });
      feedback.success("预算已更新");
      setEditing(false);
    } catch (error) {
      showApiError(error);
    }
  };

  return (
    <section className="panel anim-fade-up" style={{ animationDelay: "120ms" }}>
      <div className="panel-head">
        <span className="panel-head-title">预算</span>
        {canManage && (
          <Button size="small" icon={<EditOutlined />} onClick={() => setEditing(true)}>
            {budget ? "调整" : "设置预算"}
          </Button>
        )}
      </div>
      <div className="panel-body" style={{ display: "flex", gap: 20, alignItems: "center" }}>
        <Progress type="circle" percent={percent} size={132} strokeColor={color} trailColor="var(--hover-2)" format={() => <span style={{ fontSize: 20, fontWeight: 700, color: "var(--text-highlight)" }}>{percent}%</span>} />
        <div style={{ flex: 1, display: "grid", gap: 6, fontSize: 13 }}>
          <Row label="月度上限" value={budget ? formatMoney(budget.monthly_limit_usd) : "未设置"} />
          <Row label="本月已用" value={formatMoney(spent)} />
          <Row label="剩余" value={remainingUsd !== null ? formatMoney(Math.max(remainingUsd, 0)) : "-"} />
          <Row label="超出后" value={budget ? (budget.hard_stop ? "拒绝新的运行" : "只提醒，不拦截") : "-"} />
          {budget && budget.hard_stop && <div className="text-tertiary" style={{ fontSize: 12 }}>预算用完后，新任务会被拒绝，进行中的运行不受影响。</div>}
        </div>
      </div>
      <Modal
        open={editing}
        title={budget ? "调整预算" : "设置预算"}
        okText="保存"
        cancelText="取消"
        confirmLoading={updateBudget.isPending}
        onOk={() => form.submit()}
        onCancel={() => setEditing(false)}
        destroyOnHidden
      >
        <Form<Budget> form={form} layout="vertical" initialValues={{ monthly_limit_usd: budget?.monthly_limit_usd ?? 100, hard_stop: budget?.hard_stop ?? true }} onFinish={(values) => void submit(values)}>
          <Form.Item name="monthly_limit_usd" label="每月预算上限（元）" rules={[{ required: true, message: "请输入预算上限" }]}>
            <InputNumber min={0} precision={2} style={{ width: "100%" }} />
          </Form.Item>
          <Form.Item name="hard_stop" label="超出预算后拒绝新运行" valuePropName="checked" extra="关闭后只在达到 80% 与 100% 时提醒">
            <Switch />
          </Form.Item>
        </Form>
      </Modal>
    </section>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div style={{ display: "flex", justifyContent: "space-between", gap: 12 }}>
      <span className="text-secondary">{label}</span>
      <span style={{ color: "var(--text-highlight)", fontWeight: 500 }}>{value}</span>
    </div>
  );
}

/** 工具调用记录：按运行 ID 过滤；管理员可以看全部成员的 */
function ToolCallsPanel({ canSeeAll }: { canSeeAll: boolean }) {
  const [scope, setScope] = useState<Scope>("me");
  const [runId, setRunId] = useState("");
  const showOwner = canSeeAll && scope === "all" && !runId.trim();
  const members = useMembers(showOwner);
  const query = useToolCalls(runId.trim() || null, scope);
  const owners = useMemo(() => new Map((members.data?.members ?? []).map((member) => [member.user_id, member.display_name || member.email.split("@")[0]])), [members.data]);
  return (
    <section className="panel anim-fade-up" style={{ animationDelay: "160ms" }}>
      <div className="panel-head">
        <span className="panel-head-title">工具调用记录</span>
        {canSeeAll && <ScopeToggle value={scope} onChange={setScope} />}
      </div>
      <div className="panel-body">
        <div className="panel-toolbar">
          <Input allowClear size="small" prefix={<SearchOutlined style={{ color: "var(--text-3)" }} />} placeholder="粘贴运行 ID 过滤" value={runId} onChange={(event) => setRunId(event.target.value)} style={{ maxWidth: 360 }} aria-label="按运行 ID 过滤" />
          <span className="text-tertiary" style={{ fontSize: 12 }}>{runId.trim() ? "" : scope === "me" ? "只显示你自己的运行" : "显示全部成员的运行"}</span>
        </div>
        {query.error ? <ErrorState compact title="无法加载工具调用" error={query.error} onRetry={() => void query.refetch()} /> : <ToolCallsTable toolCalls={query.data?.tool_calls} loading={query.isLoading} owners={showOwner ? owners : undefined} emptyText="还没有工具调用记录（只有经过审计的工具才会记录）" />}
      </div>
    </section>
  );
}
