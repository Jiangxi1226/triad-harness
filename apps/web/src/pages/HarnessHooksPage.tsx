import { useState } from "react";
import { Button, Input, Modal, Select, Switch, Table } from "antd";
import type { ColumnsType } from "antd/es/table";
import { DeleteOutlined, EditOutlined, PlusOutlined } from "@ant-design/icons";
import { Popconfirm } from "antd";
import { request, showApiError } from "../api/client";
import {
  decisionTone, formatTime, HARNESS_API, HarnessPage, JsonText, Panel, parseJsonInput, StatCards,
  useHarness, useHarnessWrite,
} from "../components/HarnessKit";
import { ErrorState } from "../components/States";
import { Chip } from "../components/Tone";
import { useCan } from "../lib/can";
import { feedback } from "../lib/feedback";

const EMPTY_HOOK = {
  name: "", event: "tool.pre_use", matcher: "*", priority: 50, impl: "observe",
  on_error: "fail-open", sync: true, enabled: true, description: "", options: '{"timeout_ms": 2000}',
};
const ERROR_POLICY_LABEL: Record<string, string> = { "fail-open": "出错时放行", "fail-closed": "出错时拦截" };
const DECISION_LABEL: Record<string, string> = { allow: "通过", ask: "待确认", deny: "拦截" };

export function HarnessHooksPage() {
  const can = useCan();
  if (!can("blueprint", "read")) return <div className="page-body"><ErrorState title="没有查看权限" error={new Error("当前角色看不到事件规则")} /></div>;
  return <HooksView canWrite={can("blueprint", "write")} />;
}

function HooksView({ canWrite }: { canWrite: boolean }) {
  const { data, loading, error, reload } = useHarness<any>(`${HARNESS_API}/hooks`);
  const { busy, run } = useHarnessWrite();
  const [event, setEvent] = useState("tool.pre_use");
  const [tool, setTool] = useState("file_editor");
  const [args, setArgs] = useState('{"command": "rm -rf /"}');
  const [testResult, setTestResult] = useState<any>(null);
  const [testing, setTesting] = useState(false);
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [form, setForm] = useState({ ...EMPTY_HOOK });

  const hooks: any[] = data?.hooks ?? [];
  const stats = data?.stats ?? { totals: {}, by_hook: {} };
  const executions: any[] = data?.executions ?? [];
  const events: string[] = data?.events ?? [];
  const impls: string[] = data?.impls ?? [];

  const dryRun = async () => {
    let parsed: unknown;
    try {
      parsed = parseJsonInput(args, "参数 args");
    } catch (err) {
      feedback.error((err as Error).message);
      return;
    }
    setTesting(true);
    try {
      const res = await request<any>(`${HARNESS_API}/hooks/test`, {
        method: "POST", body: { event, tool, args: parsed },
      });
      setTestResult(res);
      reload();
    } catch (err) {
      showApiError(err);
    } finally {
      setTesting(false);
    }
  };

  const toggle = async (hook: any, enabled: boolean) => {
    const result = await run(hook.name, `${HARNESS_API}/hooks/${encodeURIComponent(hook.name)}`, "PUT", { enabled },
      enabled ? "规则已启用" : "规则已停用");
    if (result) reload();
  };

  const remove = async (name: string) => {
    const result = await run(name, `${HARNESS_API}/hooks/${encodeURIComponent(name)}`, "DELETE", undefined, "规则已删除");
    if (result) reload();
  };

  const openEdit = (hook: any) => {
    setForm({
      name: hook.name,
      event: hook.event ?? "tool.pre_use",
      matcher: hook.matcher ?? "*",
      priority: Number(hook.priority ?? 50),
      impl: hook.impl ?? "observe",
      on_error: hook.on_error ?? "fail-open",
      sync: Boolean(hook.sync ?? true),
      enabled: Boolean(hook.enabled ?? true),
      description: hook.description ?? "",
      options: JSON.stringify(hook.options ?? {}, null, 2),
    });
    setEditing(hook.name);
  };

  const closeForm = () => {
    setCreating(false);
    setEditing(null);
    setForm({ ...EMPTY_HOOK });
  };

  const save = async () => {
    let options: unknown;
    try {
      options = parseJsonInput(form.options, "扩展参数");
    } catch (err) {
      feedback.error((err as Error).message);
      return;
    }
    const { name, ...rest } = form;
    const body = { ...rest, priority: Number(form.priority) || 50, options };
    if (editing) {
      const result = await run("save", `${HARNESS_API}/hooks/${encodeURIComponent(editing)}`, "PUT", body, "规则已更新");
      if (result) {
        closeForm();
        reload();
      }
      return;
    }
    const result = await run("create", `${HARNESS_API}/hooks`, "POST", { name, ...body }, "规则已创建");
    if (result) {
      closeForm();
      reload();
    }
  };

  const hookColumns: ColumnsType<any> = [
    {
      title: "规则", dataIndex: "name", key: "name", width: 190,
      render: (_: unknown, row) => (
        <div>
          <div style={{ fontWeight: 600 }}>{row.name} {row.builtin && <span className="text-tertiary" style={{ fontSize: 11, fontWeight: 400 }}>内置</span>}</div>
          <div className="text-tertiary" style={{ fontSize: 12 }}>{row.description || row.impl}</div>
        </div>
      ),
    },
    { title: "触发事件", dataIndex: "event", key: "event", width: 170, render: (v: string) => <span className="mono">{v}</span> },
    { title: "匹配工具", dataIndex: "matcher", key: "matcher", width: 100, render: (v: string) => <span className="mono">{v}</span> },
    { title: "处理方式", dataIndex: "impl", key: "impl", width: 130, render: (v: string) => <Chip tone="neutral">{v}</Chip> },
    { title: "优先级", dataIndex: "priority", key: "priority", width: 76, sorter: (a, b) => a.priority - b.priority },
    { title: "失败策略", dataIndex: "on_error", key: "on_error", width: 110, render: (v: string) => <Chip tone={v === "fail-closed" ? "warning" : "neutral"}>{ERROR_POLICY_LABEL[v] ?? v}</Chip> },
    {
      title: "启用", dataIndex: "enabled", key: "enabled", width: 78,
      render: (v: boolean, row) => (
        <Switch size="small" checked={v} disabled={!canWrite || busy === row.name} onChange={(checked) => toggle(row, checked)} />
      ),
    },
    {
      title: "操作", key: "ops", width: 150,
      render: (_: unknown, row) => (
        <div style={{ display: "flex", gap: 2 }}>
          <Button size="small" type="text" icon={<EditOutlined />} disabled={!canWrite} onClick={() => openEdit(row)}>编辑</Button>
          {!row.builtin && (
            <Popconfirm title="删除这条规则？" disabled={!canWrite} onConfirm={() => remove(row.name)}>
              <Button size="small" danger type="text" icon={<DeleteOutlined />} disabled={!canWrite || busy === row.name}>删除</Button>
            </Popconfirm>
          )}
        </div>
      ),
    },
  ];

  const executionColumns: ColumnsType<any> = [
    { title: "时间", dataIndex: "ts", key: "ts", width: 160, render: (v: string) => formatTime(v) },
    { title: "规则", dataIndex: "name", key: "name", width: 140, render: (v: string) => <span className="mono">{v}</span> },
    { title: "事件", dataIndex: "event", key: "event", width: 160, render: (v: string) => <span className="mono">{v}</span> },
    { title: "判定", dataIndex: "decision", key: "decision", width: 80, render: (v: string) => <Chip tone={decisionTone(v)}>{DECISION_LABEL[v || "allow"] ?? (v || "通过")}</Chip> },
    { title: "原因", dataIndex: "reason", key: "reason", ellipsis: true, render: (v: string) => v || "-" },
    { title: "耗时", key: "ms", width: 80, render: (_: unknown, row) => `${row.detail?.duration_ms ?? 0} ms` },
  ];

  return (
    <HarnessPage
      title="事件规则"
      description="配置工具调用等环节的检查规则，按优先级依次判定，支持试运行和记录结果。"
      loading={loading}
      error={error}
      onReload={reload}
      extra={canWrite && (
        <Button size="small" type="primary" icon={<PlusOutlined />} onClick={() => setCreating(true)}>新建规则</Button>
      )}
    >
      <div className="page-stack">
        <StatCards items={[
          { label: "规则总数", value: hooks.length, hint: `启用 ${hooks.filter((h) => h.enabled).length}` },
          { label: "累计触发", value: stats.totals?.total ?? 0 },
          { label: "已拦截", value: stats.totals?.deny ?? 0 },
          { label: "待确认", value: stats.totals?.ask ?? 0 },
        ]} />

        <Panel title="试运行测试">
          <div className="page-stack" style={{ gap: 10 }}>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
              <div>
                <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>触发事件</div>
                <Select
                  style={{ width: "100%" }}
                  value={event}
                  options={(events.length ? events : [event]).map((item) => ({ label: item, value: item }))}
                  onChange={setEvent}
                />
              </div>
              <div>
                <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>工具</div>
                <Input value={tool} onChange={(e) => setTool(e.target.value)} placeholder="例如 file_editor / shell / office.document" />
              </div>
            </div>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>参数（JSON）</div>
              <Input.TextArea rows={3} value={args} onChange={(e) => setArgs(e.target.value)} className="mono" />
            </div>
            <div style={{ display: "flex", gap: 8 }}>
              <Button type="primary" loading={testing} onClick={dryRun}>试运行</Button>
              {testResult && (
                <Button onClick={() => setTestResult(null)}>清空结果</Button>
              )}
            </div>
            {testResult && (
              <div className="page-stack" style={{ gap: 8 }}>
                <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                  <Chip tone={decisionTone(testResult.decision)}>{DECISION_LABEL[testResult.decision] ?? testResult.decision}</Chip>
                  {testResult.reason && <span className="text-tertiary">{testResult.reason}</span>}
                  {testResult.hook_error && <Chip tone="warning">规则异常</Chip>}
                </div>
                {(testResult.logs ?? []).length > 0 && (
                  <Table
                    size="small" rowKey={(row: any) => `${row.hook}-${row.impl}`} pagination={false}
                    dataSource={testResult.logs}
                    columns={[
                      { title: "规则", dataIndex: "hook", render: (v: string) => <span className="mono">{v}</span> },
                      { title: "处理方式", dataIndex: "impl" },
                      { title: "判定", dataIndex: "decision", render: (v: string) => <Chip tone={decisionTone(v)}>{DECISION_LABEL[v] ?? v}</Chip> },
                      { title: "原因", dataIndex: "reason", ellipsis: true },
                      { title: "耗时", dataIndex: "duration_ms", render: (v: number) => `${v} ms` },
                    ]}
                  />
                )}
                {(testResult.updated_input || testResult.additional_context?.length > 0) && (
                  <JsonText value={{ updated_input: testResult.updated_input, additional_context: testResult.additional_context }} maxHeight={180} />
                )}
              </div>
            )}
          </div>
        </Panel>

        <Panel title="规则列表">
          <Table size="small" rowKey="name" loading={loading} dataSource={hooks} columns={hookColumns} pagination={false} scroll={{ x: 980 }} />
        </Panel>

        <Panel title="执行记录">
          <Table size="small" rowKey="id" loading={loading} dataSource={executions} columns={executionColumns} pagination={{ pageSize: 10, hideOnSinglePage: true }} />
        </Panel>
      </div>

      <Modal
        title={editing ? `编辑规则：${editing}` : "新建事件规则"}
        open={creating || Boolean(editing)}
        onCancel={closeForm}
        onOk={() => void save()}
        confirmLoading={busy === "create" || busy === "save"}
        okText={editing ? "保存" : "创建"}
        width={620}
        destroyOnClose
      >
        <div className="page-stack" style={{ gap: 10 }}>
          <div>
            <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>名称</div>
            <Input value={form.name} disabled={Boolean(editing)} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="例如 交付前检查" />
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>触发事件</div>
              <Select
                style={{ width: "100%" }} value={form.event}
                options={(events.length ? events : [form.event]).map((item) => ({ label: item, value: item }))}
                onChange={(value) => setForm({ ...form, event: value })}
              />
            </div>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>处理方式</div>
              <Select
                style={{ width: "100%" }} value={form.impl}
                options={(impls.length ? impls : [form.impl]).map((item) => ({ label: item, value: item }))}
                onChange={(value) => setForm({ ...form, impl: value })}
              />
            </div>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>匹配工具（正则，* 表示全部）</div>
              <Input value={form.matcher} onChange={(e) => setForm({ ...form, matcher: e.target.value })} />
            </div>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>优先级</div>
              <Input type="number" value={form.priority} onChange={(e) => setForm({ ...form, priority: Number(e.target.value) })} />
            </div>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>失败策略</div>
              <Select
                style={{ width: "100%" }} value={form.on_error}
                options={[{ label: "出错时放行", value: "fail-open" }, { label: "出错时拦截", value: "fail-closed" }]}
                onChange={(value) => setForm({ ...form, on_error: value })}
              />
            </div>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>同步执行</div>
              <Switch checked={form.sync} onChange={(checked) => setForm({ ...form, sync: checked })} />
            </div>
          </div>
          <div>
            <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>说明</div>
            <Input value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
          </div>
          <div>
            <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>扩展参数（JSON）</div>
            <Input.TextArea rows={3} className="mono" value={form.options} onChange={(e) => setForm({ ...form, options: e.target.value })} />
          </div>
        </div>
      </Modal>
    </HarnessPage>
  );
}
