import { useState } from "react";
import { Button, Table } from "antd";
import type { ColumnsType } from "antd/es/table";
import { decisionTone, HARNESS_API, JsonText, shortId, StatCards, useHarness } from "./HarnessKit";
import { Chip } from "./Tone";

const KIND_TONE: Record<string, "info" | "purple" | "success" | "warning" | "error" | "neutral"> = {
  tool: "info", model: "purple", context: "warning", subagent: "purple", approval: "warning",
  error: "error", eval: "success", runtime: "neutral", artifact: "success", plan: "neutral", event: "neutral",
};

export function TracePanel({ runId }: { runId: string }) {
  const { data, loading, error, reload } = useHarness<any>(`${HARNESS_API}/runs/${encodeURIComponent(runId)}/trace`);
  const [detail, setDetail] = useState<any>(null);
  if (error) return <div className="text-tertiary">Trace 加载失败：{(error as Error)?.message ?? "请稍后重试"}</div>;
  const spans: any[] = data?.spans ?? [];
  const summary = data?.summary ?? { spans: 0, errors: 0, duration_ms: 0, kinds: {} };
  const baseStart = spans.length ? Math.min(...spans.map((span) => Number(span.start_ms) || 0)) : 0;

  const columns: ColumnsType<any> = [
    { title: "时间线", key: "offset", width: 110, render: (_: unknown, row) => <span className="mono" style={{ fontSize: 12 }}>+{Math.max(0, Number(row.start_ms) - baseStart)} ms</span> },
    {
      title: "Span", dataIndex: "name", key: "name",
      render: (v: string, row) => (
        <div>
          <div style={{ fontWeight: 600, fontSize: 13 }}>{v}</div>
          <div className="mono text-tertiary" style={{ fontSize: 11 }}>{shortId(row.span_id, 12)}{row.trace_id ? ` · ${shortId(row.trace_id, 12)}` : ""}</div>
        </div>
      ),
    },
    { title: "类型", dataIndex: "kind", key: "kind", width: 96, render: (v: string) => <Chip tone={KIND_TONE[v] ?? "neutral"}>{v}</Chip> },
    { title: "状态", dataIndex: "status", key: "status", width: 82, render: (v: string) => <Chip tone={decisionTone(v)}>{v}</Chip> },
    { title: "耗时", dataIndex: "duration_ms", key: "duration_ms", width: 90, sorter: (a, b) => Number(a.duration_ms) - Number(b.duration_ms), render: (v: number) => `${v ?? 0} ms` },
    {
      title: "属性", key: "attrs", ellipsis: true,
      render: (_: unknown, row) => {
        const attrs = row.attrs ?? {};
        const parts = ["tool", "agent", "model", "status", "body"].map((key) => attrs[key]).filter(Boolean);
        return parts.length ? String(parts.join(" · ")).slice(0, 160) : <span className="text-tertiary">-</span>;
      },
    },
  ];

  return (
    <div className="page-stack" style={{ gap: 10 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
        <StatCards items={[
          { label: "Span 数", value: summary.spans ?? 0 },
          { label: "错误 Span", value: summary.errors ?? 0 },
          { label: "总耗时", value: `${summary.duration_ms ?? 0} ms` },
          { label: "类型分布", value: <span style={{ fontSize: 12 }}>{Object.entries(summary.kinds ?? {}).map(([key, count]) => `${key}:${count}`).join(" · ") || "-"}</span> },
        ]} />
      </div>
      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
        <span className="text-tertiary" style={{ fontSize: 12 }}>按执行过程自动记录工具调用、模型用量、压缩、审批与子代理等环节，按时间排序。</span>
        <span style={{ flex: 1 }} />
        <Button size="small" loading={loading} onClick={reload}>刷新 Trace</Button>
      </div>
      {spans.length === 0 ? (
        <div className="text-tertiary">这次运行还没有调用记录，开始执行后会显示在这里。</div>
      ) : (
        <Table
          size="small" rowKey="span_id" dataSource={spans} columns={columns} loading={loading}
          pagination={{ pageSize: 12, showSizeChanger: false }} scroll={{ x: 760 }}
          onRow={(row) => ({ onClick: () => setDetail(row), style: { cursor: "pointer" } })}
        />
      )}
      {detail && (
        <div>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
            <span className="section-title">{detail.name}</span>
            <Button size="small" onClick={() => setDetail(null)}>收起</Button>
          </div>
          <JsonText value={detail} maxHeight={220} />
        </div>
      )}
    </div>
  );
}
