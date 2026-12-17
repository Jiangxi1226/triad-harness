import { useState } from "react";
import { Button, Input, Modal, Select, Switch, Table } from "antd";
import type { ColumnsType } from "antd/es/table";
import { PlusOutlined } from "@ant-design/icons";
import { request, showApiError } from "../api/client";
import {
  decisionTone, formatTime, HARNESS_API, HarnessPage, JsonText, Panel, parseJsonInput,
  StatCards, useHarness, useHarnessWrite,
} from "../components/HarnessKit";
import { ErrorState } from "../components/States";
import { Chip } from "../components/Tone";
import { useCan } from "../lib/can";
import { feedback } from "../lib/feedback";

const EMPTY_RULE = {
  name: "", priority: 50, effect: "ask", roles: "member", tools: "*", conditions: "{}", constraints: "{}",
  reason: "", description: "",
};
const EFFECT_LABEL: Record<string, string> = { allow: "放行", deny: "拒绝", ask: "需要确认" };

export function HarnessPolicyPage() {
  const can = useCan();
  if (!can("blueprint", "read")) return <div className="page-body"><ErrorState title="没有查看权限" error={new Error("当前角色看不到权限管理")} /></div>;
  return <PolicyView canWrite={can("blueprint", "write")} />;
}

function PolicyView({ canWrite }: { canWrite: boolean }) {
  const { data, loading, error, reload } = useHarness<any>(`${HARNESS_API}/policy`);
  const { busy, run } = useHarnessWrite();
  const [role, setRole] = useState("member");
  const [tool, setTool] = useState("write_file");
  const [args, setArgs] = useState('{"path": "out/report.docx"}');
  const [subject, setSubject] = useState("local-user");
  const [result, setResult] = useState<any>(null);
  const [editing, setEditing] = useState<any>(null);

  const rules: any[] = data?.rules ?? [];
  const tokens: any[] = data?.tokens ?? [];
  const logs: any[] = data?.logs ?? [];

  const simulate = async () => {
    let parsed: unknown;
    try {
      parsed = parseJsonInput(args, "参数");
    } catch (err) {
      feedback.error((err as Error).message);
      return;
    }
    try {
      const res = await request<any>(`${HARNESS_API}/policy/check`, {
        method: "POST", body: { role, tool, args: parsed, subject },
      });
      setResult(res);
      reload();
    } catch (err) {
      showApiError(err);
    }
  };

  const saveRule = async () => {
    if (!editing) return;
    let conditions: unknown;
    let constraints: unknown;
    try {
      conditions = parseJsonInput(editing.conditions, "适用条件");
      constraints = parseJsonInput(editing.constraints, "约束");
    } catch (err) {
      feedback.error((err as Error).message);
      return;
    }
    const body = {
      name: editing.name, priority: Number(editing.priority) || 50, effect: editing.effect,
      roles: String(editing.roles).split(",").map((s: string) => s.trim()).filter(Boolean),
      tools: String(editing.tools).split(",").map((s: string) => s.trim()).filter(Boolean),
      conditions, constraints, reason: editing.reason, description: editing.description,
    };
    const isNew = !editing.originalName;
    const path = isNew ? `${HARNESS_API}/policy/rules` : `${HARNESS_API}/policy/rules/${encodeURIComponent(editing.originalName)}`;
    const saved = await run("rule", path, isNew ? "POST" : "PUT", body, isNew ? "规则已创建" : "规则已更新");
    if (saved) {
      setEditing(null);
      reload();
    }
  };

  const columns: ColumnsType<any> = [
    { title: "优先级", dataIndex: "priority", width: 72, sorter: (a, b) => a.priority - b.priority },
    {
      title: "规则", dataIndex: "name", width: 190,
      render: (v: string, row) => (
        <div>
          <div style={{ fontWeight: 600 }}>{v}{row.builtin && <span className="text-tertiary" style={{ fontSize: 11, marginLeft: 6 }}>内置</span>}</div>
          <div className="text-tertiary" style={{ fontSize: 12 }}>{row.description || row.reason}</div>
        </div>
      ),
    },
    { title: "处理方式", dataIndex: "effect", width: 90, render: (v: string) => <Chip tone={decisionTone(v)}>{EFFECT_LABEL[v] ?? v}</Chip> },
    { title: "角色", dataIndex: "roles", width: 120, render: (v: string[]) => (v ?? []).join(", ") },
    { title: "工具", dataIndex: "tools", width: 210, render: (v: string[]) => <span className="mono" style={{ fontSize: 12 }}>{(v ?? []).slice(0, 3).join(", ")}{(v ?? []).length > 3 ? ` +${v.length - 3}` : ""}</span> },
    {
      title: "约束", dataIndex: "constraints", width: 150,
      render: (v: Record<string, unknown>) => Object.keys(v ?? {}).length === 0 ? <span className="text-tertiary">-</span> : <span className="mono" style={{ fontSize: 11 }}>{JSON.stringify(v)}</span>,
    },
    {
      title: "启用", width: 64,
      render: (_: unknown, row) => (
        <Switch size="small" checked={row.enabled} disabled={!canWrite || busy === row.name} onChange={async (checked) => {
          const saved = await run(row.name, `${HARNESS_API}/policy/rules/${encodeURIComponent(row.name)}`, "PUT", { enabled: checked }, checked ? "已启用" : "已停用");
          if (saved) reload();
        }} />
      ),
    },
    {
      title: "操作", width: 130,
      render: (_: unknown, row) => (
        <div style={{ display: "flex", gap: 2 }}>
          <Button size="small" type="text" disabled={!canWrite} onClick={() => setEditing({
            originalName: row.name, name: row.name, priority: row.priority, effect: row.effect,
            roles: (row.roles ?? []).join(","), tools: (row.tools ?? []).join(","),
            conditions: JSON.stringify(row.conditions ?? {}, null, 2), constraints: JSON.stringify(row.constraints ?? {}, null, 2),
            reason: row.reason ?? "", description: row.description ?? "",
          })}>编辑</Button>
          <Button size="small" type="text" danger disabled={!canWrite || row.builtin} onClick={async () => {
            const saved = await run(row.name, `${HARNESS_API}/policy/rules/${encodeURIComponent(row.name)}`, "DELETE", undefined, "已删除");
            if (saved) reload();
          }}>删除</Button>
        </div>
      ),
    },
  ];

  const tokenColumns: ColumnsType<any> = [
    { title: "令牌", dataIndex: "token_id", width: 180, render: (v: string) => <span className="mono" style={{ fontSize: 12 }}>{v}</span> },
    { title: "主体 / 角色", width: 140, render: (_: unknown, row) => `${row.subject} · ${row.role}` },
    { title: "工具", dataIndex: "tool", width: 150 },
    { title: "资源范围", dataIndex: "resource_scope", width: 160, render: (v: string) => <span className="mono" style={{ fontSize: 12 }}>{v}</span> },
    { title: "次数", width: 80, render: (_: unknown, row) => `${row.used}/${row.max_uses}` },
    {
      title: "状态", width: 90,
      render: (_: unknown, row) => row.expired ? <Chip tone="error">已过期</Chip> : row.exhausted ? <Chip tone="neutral">已用尽</Chip> : <Chip tone="success">有效</Chip>,
    },
    { title: "过期时间", dataIndex: "expires_at", width: 160, render: (v: string) => formatTime(v) },
  ];

  return (
    <HarnessPage
      title="权限管理"
      description="按角色、工具、路径与域名设置放行、拒绝或需要确认，可为受控放行签发一次性令牌，并支持先模拟判定效果。"
      loading={loading}
      error={error}
      onReload={reload}
      extra={canWrite && <Button type="primary" icon={<PlusOutlined />} onClick={() => setEditing({ ...EMPTY_RULE })}>新建规则</Button>}
    >
      {!data ? <div className="text-tertiary">加载中…</div> : (
        <>
          <StatCards items={[
            { label: "规则总数", value: rules.length, hint: `启用 ${rules.filter((r) => r.enabled).length} 条` },
            { label: "一次性令牌", value: tokens.length, hint: `有效 ${tokens.filter((t) => !t.expired && !t.exhausted).length} 个` },
            { label: "近期判定", value: logs.length, hint: "最新 80 条" },
          ]} />

          <Panel title="判定模拟器">
            <div style={{ display: "grid", gridTemplateColumns: "130px 160px 170px 1fr auto", gap: 8, alignItems: "start" }}>
              <Select value={role} onChange={setRole} options={(data.roles ?? []).map((item: string) => ({ value: item, label: item }))} />
              <Input value={tool} onChange={(e) => setTool(e.target.value)} placeholder="工具名" />
              <Input value={subject} onChange={(e) => setSubject(e.target.value)} placeholder="主体" />
              <Input.TextArea value={args} onChange={(e) => setArgs(e.target.value)} autoSize={{ minRows: 1, maxRows: 4 }} placeholder="参数 JSON" />
              <Button type="primary" onClick={() => void simulate()}>判定</Button>
            </div>
            {result && (
              <div style={{ marginTop: 12, display: "grid", gap: 10 }}>
                <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                  <Chip tone={decisionTone(result.effect)}>{EFFECT_LABEL[result.effect] ?? result.effect}</Chip>
                  <span>命中规则：<strong>{result.rule}</strong></span>
                  <span className="text-tertiary">{result.reason}</span>
                  <span className="text-tertiary">资源：{result.resource?.type}:{result.resource?.value}</span>
                </div>
                {result.token && (
                  <div className="notice-card"><div className="notice-card-body">
                    <div className="notice-card-desc">已签发一次性令牌</div>
                    <div className="mono" style={{ fontSize: 12 }}>{result.token.token_id} · 范围 {result.token.resource_scope} · 最多 {result.token.max_uses} 次 · 至 {formatTime(result.token.expires_at)}</div>
                  </div></div>
                )}
                <Table
                  size="small" rowKey={(row: any) => `${row.rule}-${row.priority}`} pagination={false}
                  dataSource={result.considered ?? []}
                  columns={[
                    { title: "顺序", width: 80, render: (_: unknown, __: unknown, index?: number) => (index ?? 0) + 1 },
                    { title: "规则", dataIndex: "rule" },
                    { title: "优先级", dataIndex: "priority", width: 80 },
                    { title: "条件命中", dataIndex: "matched", width: 90, render: (v: boolean) => <Chip tone={v ? "success" : "neutral"}>{v ? "命中" : "跳过"}</Chip> },
                    { title: "说明", dataIndex: "note" },
                  ]}
                />
              </div>
            )}
          </Panel>

          <Panel title={`规则列表（${rules.length}）`}>
            <Table size="small" rowKey="name" dataSource={rules} columns={columns} pagination={false} scroll={{ x: 1040 }} />
          </Panel>

          <Panel title="一次性令牌">
            {tokens.length === 0 ? <div className="text-tertiary">还没有签发令牌，在模拟器中命中带约束的放行规则即可生成。</div> : (
              <Table size="small" rowKey="token_id" dataSource={tokens} columns={tokenColumns} pagination={{ pageSize: 8, showSizeChanger: false }} scroll={{ x: 900 }} />
            )}
          </Panel>

          <Panel title="判定记录">
            {logs.length === 0 ? <div className="text-tertiary">暂无判定记录</div> : (
              <Table
                size="small" rowKey="id" dataSource={logs} pagination={{ pageSize: 10, showSizeChanger: false }} scroll={{ x: 760 }}
                columns={[
                  { title: "时间", dataIndex: "ts", width: 160, render: (v: string) => formatTime(v) },
                  { title: "工具", dataIndex: "name", width: 150 },
                  { title: "判定", dataIndex: "decision", width: 90, render: (v: string) => <Chip tone={decisionTone(v)}>{EFFECT_LABEL[v] ?? v}</Chip> },
                  { title: "规则", width: 150, render: (_: unknown, row) => row.detail?.rule ?? "-" },
                  { title: "原因", dataIndex: "reason" },
                ]}
              />
            )}
          </Panel>

          <Modal
            title={editing?.originalName ? `编辑规则：${editing.originalName}` : "新建规则"}
            open={Boolean(editing)} onCancel={() => setEditing(null)} onOk={() => void saveRule()} confirmLoading={busy === "rule"}
            okText="保存" width={640}
          >
            {editing && (
              <div style={{ display: "grid", gap: 10 }}>
                <div style={{ display: "grid", gridTemplateColumns: "1fr 100px 120px", gap: 8 }}>
                  <Input addonBefore="名称" value={editing.name} disabled={Boolean(editing.originalName)} onChange={(e) => setEditing({ ...editing, name: e.target.value })} />
                  <Input addonBefore="优先级" type="number" value={editing.priority} onChange={(e) => setEditing({ ...editing, priority: e.target.value })} />
                  <Select value={editing.effect} onChange={(value) => setEditing({ ...editing, effect: value })} options={Object.entries(EFFECT_LABEL).map(([value, label]) => ({ value, label }))} />
                </div>
                <Input addonBefore="角色" value={editing.roles} onChange={(e) => setEditing({ ...editing, roles: e.target.value })} placeholder="逗号分隔：admin, member, subagent, worker 或 *" />
                <Input addonBefore="工具" value={editing.tools} onChange={(e) => setEditing({ ...editing, tools: e.target.value })} placeholder="逗号分隔，支持通配符：read_file, office.*" />
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                  <Input.TextArea value={editing.conditions} onChange={(e) => setEditing({ ...editing, conditions: e.target.value })} autoSize={{ minRows: 3 }} placeholder='conditions，如 {"path_prefix": ["out/"]}' />
                  <Input.TextArea value={editing.constraints} onChange={(e) => setEditing({ ...editing, constraints: e.target.value })} autoSize={{ minRows: 3 }} placeholder='constraints，如 {"max_uses": 1, "ttl_s": 300}' />
                </div>
                <Input value={editing.reason} onChange={(e) => setEditing({ ...editing, reason: e.target.value })} placeholder="判定原因（展示给用户与日志）" />
                <Input value={editing.description} onChange={(e) => setEditing({ ...editing, description: e.target.value })} placeholder="规则说明" />
                {editing.conditions && !editing.originalName && <JsonText value={{ tip: "conditions / constraints 必须是合法 JSON" }} maxHeight={70} />}
              </div>
            )}
          </Modal>
        </>
      )}
    </HarnessPage>
  );
}
