import { useState } from "react";
import { Button, Input, InputNumber, Modal, Select, Switch, Table } from "antd";
import type { ColumnsType } from "antd/es/table";
import { DeleteOutlined, EditOutlined, PlusOutlined, PlayCircleOutlined } from "@ant-design/icons";
import { request, showApiError } from "../api/client";
import {
  decisionTone, formatTime, HARNESS_API, HarnessPage, Panel, StatCards, useHarness, useHarnessWrite,
} from "../components/HarnessKit";
import { ErrorState } from "../components/States";
import { Chip } from "../components/Tone";
import { useCan } from "../lib/can";
import { feedback } from "../lib/feedback";

const CATEGORY_LABEL: Record<string, string> = { Q: "质量", C: "成本与安全", E: "综合" };
const EMPTY_CASE = {
  name: "", category: "Q", weight: 1.0, description: "",
  min_success_rate: "", min_completed_runs: "", require_artifact: false, artifact_glob: "", output_contains: "",
};
const COUNT_LABEL: Record<string, string> = {
  done: "已完成", failed: "失败", cancelled: "已取消", queued: "等待中", running: "进行中",
  ok: "成功", error: "失败", allow: "通过", ask: "待确认", deny: "拦截",
};
const countText = (value: Record<string, number> | undefined) =>
  Object.entries(value ?? {}).map(([key, count]) => `${COUNT_LABEL[key] ?? key} ${count}`).join(" · ") || "暂无";

export function HarnessEvalPage() {
  const can = useCan();
  if (!can("blueprint", "read")) return <div className="page-body"><ErrorState title="没有查看权限" error={new Error("当前角色看不到运行分析")} /></div>;
  return <EvalView canWrite={can("blueprint", "write")} />;
}

function EvalView({ canWrite }: { canWrite: boolean }) {
  const { data, loading, error, reload } = useHarness<any>(`${HARNESS_API}/eval`);
  const metricsState = useHarness<any>(`${HARNESS_API}/metrics`);
  const { busy, run } = useHarnessWrite();
  const [running, setRunning] = useState(false);
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [form, setForm] = useState({ ...EMPTY_CASE });

  const cases: any[] = data?.cases ?? [];
  const runs: any[] = data?.runs ?? [];
  const latest = data?.latest ?? null;
  const gate = data?.gate ?? { passed: false, threshold: { Q: 0.9, C: 0.9, E: 0.9 } };
  const metrics = metricsState.data;

  const closeForm = () => {
    setCreating(false);
    setEditing(null);
    setForm({ ...EMPTY_CASE });
  };

  const openEdit = (row: any) => {
    const criteria = row.criteria ?? {};
    setForm({
      name: row.name ?? "",
      category: row.category ?? "Q",
      weight: Number(row.weight ?? 1),
      description: row.description ?? "",
      min_success_rate: criteria.min_success_rate != null ? String(criteria.min_success_rate) : "",
      min_completed_runs: criteria.min_completed_runs != null ? String(criteria.min_completed_runs) : "",
      require_artifact: Boolean(criteria.require_artifact ?? criteria.artifact_glob),
      artifact_glob: criteria.artifact_glob ?? "",
      output_contains: criteria.output_contains ?? "",
    });
    setEditing(row.id);
  };

  const runEval = async () => {
    setRunning(true);
    try {
      const res = await request<any>(`${HARNESS_API}/eval/run`, { method: "POST" });
      feedback.success(`分析完成：综合得分 ${res.run?.e ?? "-"}`);
      reload();
      metricsState.reload();
    } catch (err) {
      showApiError(err);
    } finally {
      setRunning(false);
    }
  };

  const saveCase = async () => {
    if (!form.name.trim()) {
      feedback.error("用例名不能为空");
      return;
    }
    const criteria: Record<string, unknown> = {};
    if (form.min_success_rate !== "") criteria.min_success_rate = Number(form.min_success_rate);
    if (form.min_completed_runs !== "") criteria.min_completed_runs = Number(form.min_completed_runs);
    if (form.require_artifact) {
      criteria.require_artifact = true;
      if (form.artifact_glob.trim()) criteria.artifact_glob = form.artifact_glob.trim();
    }
    if (form.output_contains.trim()) criteria.output_contains = form.output_contains.trim();
    if (Object.keys(criteria).length === 0) {
      feedback.error("请至少填写一项合格标准：成功率、完成次数、产物要求或输出包含");
      return;
    }
    const body = {
      name: form.name, category: form.category, weight: Number(form.weight) || 1,
      description: form.description, criteria,
    };
    if (editing) {
      const res = await run("save", `${HARNESS_API}/eval/cases/${encodeURIComponent(editing)}`, "PUT", body, "检查用例已更新");
      if (res) {
        closeForm();
        reload();
      }
      return;
    }
    const res = await run("case", `${HARNESS_API}/eval/cases`, "POST", body, "检查用例已添加");
    if (res) {
      closeForm();
      reload();
    }
  };

  const removeCase = async (id: string) => {
    const res = await run(id, `${HARNESS_API}/eval/cases/${encodeURIComponent(id)}`, "DELETE", undefined, "检查用例已删除");
    if (res) reload();
  };

  const resultColumns: ColumnsType<any> = [
    { title: "检查项", dataIndex: "name", key: "name", width: 180 },
    { title: "维度", dataIndex: "category", key: "category", width: 100, render: (v: string) => <Chip tone={v === "Q" ? "info" : "purple"}>{CATEGORY_LABEL[v] ?? v}</Chip> },
    { title: "权重", dataIndex: "weight", key: "weight", width: 70 },
    {
      title: "得分", dataIndex: "score", key: "score", width: 90,
      render: (v: number) => <Chip tone={v >= 0.9 ? "success" : v >= 0.6 ? "warning" : "error"}>{Number(v).toFixed(3)}</Chip>,
    },
    {
      title: "检查项", key: "checks",
      render: (_: unknown, row) => (
        <div style={{ display: "grid", gap: 2 }}>
          {(row.checks ?? []).map((check: any, index: number) => (
            <div key={index} style={{ fontSize: 12 }}>
              <Chip tone={check.passed ? "success" : "error"}>{check.passed ? "通过" : "未过"}</Chip>{" "}
              <span>{check.name}</span> <span className="text-tertiary">· {check.detail}</span>
            </div>
          ))}
        </div>
      ),
    },
  ];

  const caseColumns: ColumnsType<any> = [
    {
      title: "用例", dataIndex: "name", key: "name",
      render: (v: string, row) => (
        <div>
          <div style={{ fontWeight: 600 }}>{v} <span className="text-tertiary" style={{ fontSize: 11 }}>{row.custom ? "自定义" : "内置"}</span></div>
          <div className="text-tertiary" style={{ fontSize: 12 }}>{row.description}</div>
        </div>
      ),
    },
    { title: "维度", dataIndex: "category", key: "category", width: 100, render: (v: string) => <Chip tone={v === "Q" ? "info" : "purple"}>{CATEGORY_LABEL[v] ?? v}</Chip> },
    { title: "权重", dataIndex: "weight", key: "weight", width: 70 },
    {
      title: "操作", key: "ops", width: 170,
      render: (_: unknown, row) => row.custom ? (
        <div style={{ display: "flex", gap: 2 }}>
          <Button size="small" type="text" icon={<EditOutlined />} disabled={!canWrite} onClick={() => openEdit(row)}>编辑</Button>
          <Button size="small" type="text" danger icon={<DeleteOutlined />} disabled={!canWrite || busy === row.id} onClick={() => void removeCase(row.id)}>删除</Button>
        </div>
      ) : <span className="text-tertiary" style={{ fontSize: 12 }}>内置</span>,
    },
  ];

  const historyColumns: ColumnsType<any> = [
    { title: "时间", dataIndex: "ts", key: "ts", width: 160, render: (v: string) => formatTime(v) },
    { title: "质量得分", dataIndex: "q", key: "q", width: 96, render: (v: number) => Number(v).toFixed(3) },
    { title: "成本与安全", dataIndex: "c", key: "c", width: 100, render: (v: number) => Number(v).toFixed(3) },
    { title: "综合得分", dataIndex: "e", key: "e", width: 96, render: (v: number) => Number(v).toFixed(3) },
    {
      title: "是否达标", dataIndex: "gate_passed", key: "gate_passed", width: 96,
      render: (v: boolean) => <Chip tone={v ? "success" : "error"}>{v ? "已达标" : "未达标"}</Chip>,
    },
    { title: "耗时", dataIndex: "duration_ms", key: "duration_ms", width: 80, render: (v: number) => `${v ?? 0} ms` },
  ];

  return (
    <HarnessPage
      title="运行分析"
      description="根据近期运行情况汇总质量与安全表现，查看近 7 天概况，并按检查用例核对结果。"
      loading={loading || metricsState.loading}
      error={error || metricsState.error}
      onReload={() => { reload(); metricsState.reload(); }}
      extra={
        <>
          {canWrite && <Button size="small" icon={<PlusOutlined />} onClick={() => setCreating(true)}>添加用例</Button>}
          <Button size="small" type="primary" icon={<PlayCircleOutlined />} loading={running || busy === "eval"} onClick={() => void runEval()}>重新分析</Button>
        </>
      }
    >
      <div className="page-stack">
        <StatCards items={[
          { label: "质量得分", value: latest ? Number(latest.q).toFixed(3) : "-", hint: `目标 ${gate.threshold?.Q ?? 0.9}` },
          { label: "成本与安全", value: latest ? Number(latest.c).toFixed(3) : "-", hint: `目标 ${gate.threshold?.C ?? 0.9}` },
          { label: "综合得分", value: latest ? Number(latest.e).toFixed(3) : "-", hint: gate.formula ?? "综合 = 0.6 × 质量 + 0.4 × 成本与安全" },
          {
            label: "达标状态", value: <Chip tone={decisionTone(gate.passed ? "pass" : "fail")}>{gate.passed ? "已达标" : "未达标"}</Chip>,
            hint: latest ? formatTime(latest.ts) : "尚未分析",
          },
        ]} />

        {metrics && (
          <Panel title="近 7 天概况">
            <div className="stat-grid" style={{ gridTemplateColumns: "repeat(4, minmax(0, 1fr))", gap: 12 }}>
              <div className="stat-card" style={{ padding: "12px 16px" }}>
                <div className="stat-card-label">运行总数 / 成功率</div>
                <div className="stat-card-value">{metrics.runs?.total ?? 0} · {Math.round((metrics.runs?.success_rate ?? 0) * 100)}%</div>
                <div className="text-tertiary" style={{ fontSize: 12 }}>{countText(metrics.runs?.by_status)}</div>
              </div>
              <div className="stat-card" style={{ padding: "12px 16px" }}>
                <div className="stat-card-label">工具调用 / 成功率</div>
                <div className="stat-card-value">{metrics.tool_calls?.total ?? 0} · {Math.round((metrics.tool_calls?.success_rate ?? 0) * 100)}%</div>
                <div className="text-tertiary" style={{ fontSize: 12 }}>{countText(metrics.tool_calls?.by_status)}</div>
              </div>
              <div className="stat-card" style={{ padding: "12px 16px" }}>
                <div className="stat-card-label">事件规则 / 权限判定</div>
                <div className="stat-card-value">{metrics.hooks?.total ?? 0} / {metrics.policy?.total ?? 0}</div>
                <div className="text-tertiary" style={{ fontSize: 12 }}>规则 {countText(metrics.hooks?.by_decision)}</div>
                <div className="text-tertiary" style={{ fontSize: 12 }}>权限 {countText(metrics.policy?.by_decision)}</div>
              </div>
              <div className="stat-card" style={{ padding: "12px 16px" }}>
                <div className="stat-card-label">调用记录 / 记忆 / 技能</div>
                <div className="stat-card-value">{metrics.spans ?? 0} / {metrics.memory?.total ?? 0} / {metrics.skills ?? 0}</div>
                <div className="text-tertiary" style={{ fontSize: 12 }}>待审批 {metrics.approvals?.pending ?? 0} · 会话 {metrics.sessions ?? 0}</div>
              </div>
            </div>
          </Panel>
        )}

        {latest ? (
          <Panel title={`最近分析结果 · ${formatTime(latest.ts)}`} extra={<Chip tone={decisionTone(latest.gate_passed ? "pass" : "fail")}>{latest.gate_passed ? "已达标" : "未达标"}</Chip>}>
            <Table size="small" rowKey="id" dataSource={latest.results ?? []} columns={resultColumns} pagination={false} scroll={{ x: 820 }} />
          </Panel>
        ) : (
          <Panel title="最近分析结果">
            <div className="text-tertiary">还没有分析记录，点击右上角「重新分析」查看结果。</div>
          </Panel>
        )}

        <Panel title={`检查用例（${cases.length}）`}>
          <Table size="small" rowKey="id" dataSource={cases} columns={caseColumns} pagination={false} scroll={{ x: 760 }} />
        </Panel>

        <Panel title={`历史记录（${runs.length}）`}>
          {runs.length === 0 ? <div className="text-tertiary">暂无历史记录</div> : (
            <Table size="small" rowKey="id" dataSource={runs} columns={historyColumns} pagination={{ pageSize: 8, hideOnSinglePage: true }} />
          )}
        </Panel>
      </div>

      <Modal
        title={editing ? "编辑检查用例" : "添加检查用例"}
        open={creating || Boolean(editing)}
        onCancel={closeForm}
        onOk={() => void saveCase()}
        confirmLoading={busy === "case" || busy === "save"}
        okText={editing ? "保存" : "创建"}
        width={640}
        destroyOnClose
      >
        <div className="page-stack" style={{ gap: 10 }}>
          <div>
            <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>用例名</div>
            <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="例如 交付物命名规范" />
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>维度</div>
              <Select
                style={{ width: "100%" }} value={form.category}
                options={[{ value: "Q", label: "质量" }, { value: "C", label: "成本与安全" }]}
                onChange={(category) => setForm({ ...form, category })}
              />
            </div>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>权重</div>
              <InputNumber style={{ width: "100%" }} min={0.1} max={5} step={0.1} value={form.weight} onChange={(v) => setForm({ ...form, weight: Number(v ?? 1) })} />
            </div>
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>最低成功率（0–1，选填）</div>
              <Input value={form.min_success_rate} onChange={(e) => setForm({ ...form, min_success_rate: e.target.value })} placeholder="例如 0.8" />
            </div>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>最少完成次数（选填）</div>
              <Input value={form.min_completed_runs} onChange={(e) => setForm({ ...form, min_completed_runs: e.target.value })} placeholder="例如 3" />
            </div>
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>要求产出文件</div>
              <Switch checked={form.require_artifact} onChange={(checked) => setForm({ ...form, require_artifact: checked })} />
            </div>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>产物文件名匹配（选填）</div>
              <Input value={form.artifact_glob} onChange={(e) => setForm({ ...form, artifact_glob: e.target.value })} placeholder="例如 *.xlsx" />
            </div>
          </div>
          <div>
            <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>输出包含（正则，选填）</div>
            <Input value={form.output_contains} onChange={(e) => setForm({ ...form, output_contains: e.target.value })} placeholder="例如 总结|报告" />
          </div>
          <div>
            <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>说明</div>
            <Input.TextArea rows={2} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
          </div>
        </div>
      </Modal>
    </HarnessPage>
  );
}
