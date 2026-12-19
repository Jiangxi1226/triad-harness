import { useRef, useState } from "react";
import type { ChangeEvent } from "react";
import { Button, Input, Modal, Segmented, Select, Table, Tabs } from "antd";
import type { ColumnsType } from "antd/es/table";
import { EditOutlined, ImportOutlined, UploadOutlined } from "@ant-design/icons";
import { request, showApiError } from "../api/client";
import {
  decisionTone, formatTime, HARNESS_API, HarnessPage, JsonText, Panel, parseJsonInput, riskTone,
  shortId, StatCards, useHarness,
} from "../components/HarnessKit";
import { ErrorState } from "../components/States";
import { Chip } from "../components/Tone";
import { useCan } from "../lib/can";
import { feedback } from "../lib/feedback";

const SOURCE_LABEL: Record<string, string> = { runtime: "平台工具", mcp: "MCP 网关", observed: "观测记录" };
const RISK_LABEL: Record<string, string> = { read: "只读", write: "写入", destructive: "破坏性", openWorld: "开放世界" };
const SIM_LABEL: Record<string, string> = { allow: "放行", deny: "拒绝", ask: "需要确认" };
const MODE_LABEL: Record<string, string> = { proxy: "代理", embedded: "内置", empty: "未配置" };
const EMPTY_MCP = { name: "", description: "", transport: "stdio", url: "", command: "", args: "[]", env: "{}", headers: "{}", tools: "" };

export function HarnessToolsPage() {
  const can = useCan();
  if (!can("blueprint", "read")) return <div className="page-body"><ErrorState title="没有查看权限" error={new Error("当前角色看不到工具与 MCP")} /></div>;
  return <ToolsView canWrite={can("blueprint", "write")} />;
}

function ToolsView({ canWrite }: { canWrite: boolean }) {
  const toolsState = useHarness<any>(`${HARNESS_API}/tools`);
  const mcpState = useHarness<any>(`${HARNESS_API}/mcp`);
  const [sourceFilter, setSourceFilter] = useState("all");
  const [riskFilter, setRiskFilter] = useState("all");
  const [keyword, setKeyword] = useState("");
  const [detail, setDetail] = useState<any>(null);
  const [tool, setTool] = useState("file_editor");
  const [role, setRole] = useState("member");
  const [args, setArgs] = useState('{"command": "view", "path": "out/report.txt"}');
  const [sim, setSim] = useState<any>(null);
  const [simBusy, setSimBusy] = useState(false);
  const [importing, setImporting] = useState(false);
  const [importText, setImportText] = useState("");
  const [importBusy, setImportBusy] = useState(false);
  const [importFailed, setImportFailed] = useState<{ name: string; error: string }[]>([]);
  const [mcpForm, setMcpForm] = useState({ ...EMPTY_MCP });
  const [editingServer, setEditingServer] = useState<string | null>(null);
  const [mcpSaving, setMcpSaving] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const tools: any[] = toolsState.data?.tools ?? [];
  const servers: any[] = mcpState.data?.servers ?? [];
  const chain: any[] = mcpState.data?.chain ?? [];
  const calls: any[] = mcpState.data?.calls ?? [];

  const shownTools = tools.filter((item) => {
    if (sourceFilter !== "all" && item.source !== sourceFilter) return false;
    if (riskFilter !== "all" && item.risk !== riskFilter) return false;
    const q = keyword.trim().toLowerCase();
    if (q && !`${item.name} ${item.description} ${item.server}`.toLowerCase().includes(q)) return false;
    return true;
  });

  const simulate = async () => {
    let parsed: unknown;
    try {
      parsed = parseJsonInput(args, "参数");
    } catch (err) {
      feedback.error((err as Error).message);
      return;
    }
    setSimBusy(true);
    try {
      const res = await request<any>(`${HARNESS_API}/tools/simulate`, { method: "POST", body: { tool, role, args: parsed } });
      setSim(res);
      toolsState.reload();
      mcpState.reload();
    } catch (err) {
      showApiError(err);
    } finally {
      setSimBusy(false);
    }
  };

  const pickImportFile = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => setImportText(String(reader.result ?? ""));
    reader.readAsText(file);
    event.target.value = "";
  };

  const closeImport = () => {
    setImporting(false);
    setImportText("");
    setImportFailed([]);
  };

  const importMcp = async () => {
    if (!importText.trim()) {
      feedback.error("请粘贴配置内容或选择配置文件");
      return;
    }
    setImportBusy(true);
    setImportFailed([]);
    try {
      const res = await request<any>(`${HARNESS_API}/mcp/import`, { method: "POST", body: { text: importText } });
      const created: string[] = res.created ?? [];
      const failed: { name: string; error: string }[] = res.failed ?? [];
      setImportFailed(failed);
      if (created.length && !failed.length) feedback.success(`已导入 ${created.length} 个 MCP 服务`);
      else if (created.length) feedback.success(`已导入 ${created.length} 个，${failed.length} 个未通过`);
      else feedback.error(failed[0]?.error || "没有导入任何 MCP 服务");
      if (created.length) {
        mcpState.reload();
        if (!failed.length) closeImport();
      }
    } catch (err) {
      showApiError(err);
    } finally {
      setImportBusy(false);
    }
  };

  const removeServer = async (server: any) => {
    try {
      await request(`${HARNESS_API}/mcp/${encodeURIComponent(server.id)}`, { method: "DELETE" });
      feedback.success("MCP 服务已删除");
      mcpState.reload();
    } catch (err) {
      showApiError(err);
    }
  };

  const openEditServer = async (server: any) => {
    try {
      const res = await request<any>(`${HARNESS_API}/mcp/${encodeURIComponent(server.id)}`);
      const cfg = res.server?.config ?? {};
      setMcpForm({
        name: res.server?.id ?? server.id,
        description: cfg.description ?? "",
        transport: cfg.transport ?? "stdio",
        url: cfg.url ?? "",
        command: cfg.command ?? "",
        args: JSON.stringify(cfg.args ?? [], null, 2),
        env: JSON.stringify(cfg.env ?? {}, null, 2),
        headers: JSON.stringify(cfg.headers ?? {}, null, 2),
        tools: (cfg.tools ?? []).join(", "),
      });
      setEditingServer(server.id);
    } catch (err) {
      showApiError(err);
    }
  };

  const saveServer = async () => {
    if (!editingServer) return;
    let args: unknown;
    let env: unknown;
    let headers: unknown;
    try {
      args = parseJsonInput(mcpForm.args, "启动参数");
      env = parseJsonInput(mcpForm.env, "环境变量");
      headers = parseJsonInput(mcpForm.headers, "请求头");
    } catch (err) {
      feedback.error((err as Error).message);
      return;
    }
    setMcpSaving(true);
    try {
      await request(`${HARNESS_API}/mcp/${encodeURIComponent(editingServer)}`, {
        method: "PUT",
        body: {
          name: mcpForm.name, description: mcpForm.description, transport: mcpForm.transport,
          url: mcpForm.url, command: mcpForm.command, args, env, headers,
          tools: mcpForm.tools.split(",").map((s) => s.trim()).filter(Boolean),
        },
      });
      feedback.success("MCP 服务已更新");
      setEditingServer(null);
      setMcpForm({ ...EMPTY_MCP });
      mcpState.reload();
    } catch (err) {
      showApiError(err);
    } finally {
      setMcpSaving(false);
    }
  };

  const toolColumns: ColumnsType<any> = [
    {
      title: "工具", dataIndex: "name", key: "name", width: 240,
      render: (v: string, row) => (
        <div>
          <div className="mono" style={{ fontWeight: 600, fontSize: 12 }}>{v}</div>
          <div className="text-tertiary" style={{ fontSize: 12 }}>{row.description}</div>
        </div>
      ),
    },
    {
      title: "来源", dataIndex: "source", key: "source", width: 84,
      render: (v: string) => <Chip tone={v === "runtime" ? "info" : v === "mcp" ? "purple" : "neutral"}>{SOURCE_LABEL[v] ?? v}</Chip>,
    },
    { title: "服务/组", dataIndex: "server", key: "server", width: 100, render: (v: string) => <span className="mono">{v}</span> },
    {
      title: "关联技能", key: "skills", width: 130,
      render: (_: unknown, row) => {
        const names: string[] = row.skills ?? [];
        if (!names.length) return <span className="text-tertiary">-</span>;
        return (
          <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
            {names.slice(0, 2).map((name) => <Chip key={name} tone="info">{name}</Chip>)}
            {names.length > 2 && <span className="text-tertiary" title={names.join(", ")}>+{names.length - 2}</span>}
          </div>
        );
      },
    },
    { title: "风险", dataIndex: "risk", key: "risk", width: 90, render: (v: string) => <Chip tone={riskTone(v)}>{RISK_LABEL[v] ?? v}</Chip> },
    {
      title: "注解", key: "annotations", width: 170,
      render: (_: unknown, row) => {
        const a = row.annotations ?? {};
        const flags = [
          a.readOnlyHint ? "readOnly" : null,
          a.destructiveHint ? "destructive" : null,
          a.openWorldHint ? "openWorld" : null,
        ].filter(Boolean);
        return flags.length ? <span className="mono" style={{ fontSize: 11 }}>{flags.join(" · ")}</span> : <span className="text-tertiary">-</span>;
      },
    },
    {
      title: "调用/成功率", key: "stats", width: 120,
      render: (_: unknown, row) => row.stats?.calls
        ? <span title={`平均 ${row.stats.avg_duration_ms} ms`}>{row.stats.calls} · {Math.round((row.stats.success_rate ?? 0) * 100)}%</span>
        : <span className="text-tertiary">0</span>,
    },
  ];

  const serverColumns: ColumnsType<any> = [
    {
      title: "MCP 服务", dataIndex: "name", key: "name",
      render: (v: string, row) => (
        <div>
          <div style={{ fontWeight: 600 }}>
            {v} <span className="mono text-tertiary" style={{ fontSize: 12 }}>{row.id}</span>
            {row.simulated && <Chip tone="warning">模拟夹具</Chip>}
          </div>
          <div className="mono text-tertiary" style={{ fontSize: 11 }}>{row.endpoint}</div>
          {row.note && <div className="text-tertiary" style={{ fontSize: 11 }}>{row.note}</div>}
        </div>
      ),
    },
    { title: "模式", dataIndex: "mode", key: "mode", width: 100, render: (v: string) => <Chip tone={v === "proxy" ? "purple" : "info"}>{MODE_LABEL[v] ?? (v || "-")}</Chip> },
    {
      title: "状态", dataIndex: "status", key: "status", width: 90,
      render: (v: string) => <Chip tone={v === "ok" ? "success" : v === "disabled" ? "neutral" : "error"}>{v === "disabled" ? "已停用" : v === "ok" ? "正常" : (v || "-")}</Chip>,
    },
    { title: "工具数", dataIndex: "tool_count", key: "tool_count", width: 76 },
    {
      title: "关联技能", key: "skills", width: 140,
      render: (_: unknown, row) => {
        const names: string[] = row.skills ?? [];
        if (!names.length) return <span className="text-tertiary">-</span>;
        return (
          <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
            {names.slice(0, 2).map((name) => <Chip key={name} tone="info">{name}</Chip>)}
            {names.length > 2 && <span className="text-tertiary" title={names.join(", ")}>+{names.length - 2}</span>}
          </div>
        );
      },
    },
    { title: "近期调用", dataIndex: "calls", key: "calls", width: 90 },
    {
      title: "工具", dataIndex: "tools", key: "tools",
      render: (v: string[], row) => (
        <span className="mono" style={{ fontSize: 11 }}>
          {(v ?? []).length ? (v ?? []).join(", ") : row.custom ? (row.description || row.transport || "自定义") : "-"}
        </span>
      ),
    },
    ...(canWrite ? [{
      title: "操作", key: "actions", width: 140,
      render: (_: unknown, row: any) => row.custom
        ? (
          <div style={{ display: "flex", gap: 2 }}>
            <Button size="small" type="text" icon={<EditOutlined />} onClick={() => void openEditServer(row)}>编辑</Button>
            <Button size="small" type="text" danger onClick={() => void removeServer(row)}>删除</Button>
          </div>
        )
        : <span className="text-tertiary">-</span>,
    } as ColumnsType<any>[number]] : []),
  ];

  const callColumns: ColumnsType<any> = [
    { title: "时间", dataIndex: "ts", key: "ts", width: 156, render: (v: string) => formatTime(v) },
    { title: "工具", dataIndex: "tool", key: "tool", width: 190, render: (v: string) => <span className="mono" style={{ fontSize: 12 }}>{v}</span> },
    { title: "状态", dataIndex: "status", key: "status", width: 76, render: (v: string) => <Chip tone={decisionTone(v)}>{v === "ok" ? "成功" : v === "error" ? "失败" : (v || "-")}</Chip> },
    { title: "耗时", dataIndex: "duration_ms", key: "duration_ms", width: 76, render: (v: number) => `${v ?? 0} ms` },
    { title: "返回大小", dataIndex: "result_size", key: "result_size", width: 90, render: (v: number) => `${v ?? 0} B` },
    { title: "运行", dataIndex: "run_id", key: "run_id", width: 100, render: (v: string) => <span className="mono" title={v}>{shortId(v)}</span> },
    { title: "参数/错误", key: "detail", ellipsis: true, render: (_: unknown, row) => row.error || JSON.stringify(row.args ?? {}) },
  ];

  return (
    <HarnessPage
      title="工具与 MCP"
      description="查看可用工具、风险等级与 MCP 服务，试算权限并查看最近调用记录。"
      loading={toolsState.loading || mcpState.loading}
      error={toolsState.error || mcpState.error}
      onReload={() => { toolsState.reload(); mcpState.reload(); }}
      extra={canWrite && <Button icon={<ImportOutlined />} onClick={() => setImporting(true)}>导入 MCP 配置</Button>}
    >
      {!toolsState.data || !mcpState.data ? <div className="text-tertiary">加载中…</div> : (
        <div className="page-stack">
          <StatCards items={[
            { label: "工具总数", value: toolsState.data.total ?? tools.length, hint: `平台 ${toolsState.data.by_source?.runtime ?? 0} · MCP ${toolsState.data.by_source?.mcp ?? 0}` },
            { label: "MCP 服务", value: servers.length, hint: `代理 ${servers.filter((s) => s.mode === "proxy").length} · 内置 ${servers.filter((s) => s.mode === "embedded").length} · 未配置 ${servers.filter((s) => s.mode === "empty").length}` },
            { label: "最近调用", value: calls.length, hint: "最新 60 条调用记录" },
          ]} />

          <Tabs
            items={[
              {
                key: "catalog",
                label: `工具目录（${tools.length}）`,
                children: (
                  <Panel
                    title="工具目录"
                    extra={
                      <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                        <Input.Search size="small" allowClear placeholder="搜索名称/说明" style={{ width: 180 }} onSearch={setKeyword} onChange={(e) => { if (!e.target.value) setKeyword(""); }} />
                        <Segmented
                          size="small" value={sourceFilter} onChange={(v) => setSourceFilter(String(v))}
                          options={[
                            { label: "全部", value: "all" }, { label: "平台工具", value: "runtime" },
                            { label: "MCP", value: "mcp" }, { label: "观测记录", value: "observed" },
                          ]}
                        />
                        <Select
                          size="small" style={{ width: 110 }} value={riskFilter} onChange={setRiskFilter}
                          options={[
                            { label: "全部风险", value: "all" }, { label: "只读", value: "read" },
                            { label: "写入", value: "write" }, { label: "破坏性", value: "destructive" },
                            { label: "开放世界", value: "openWorld" },
                          ]}
                        />
                      </div>
                    }
                  >
                    <Table
                      size="small" rowKey="name" dataSource={shownTools} columns={toolColumns} loading={toolsState.loading}
                      pagination={{ pageSize: 12, showSizeChanger: false }} scroll={{ x: 900 }}
                      onRow={(row) => ({ onClick: () => setDetail(row), style: { cursor: "pointer" } })}
                    />
                  </Panel>
                ),
              },
              {
                key: "simulate",
                label: "调用检查",
                children: (
                  <Panel title="工具调用检查">
                    <div className="grid-auto" style={{ gap: 8, alignItems: "start" }}>
                      <Select
                        value={tool} onChange={setTool} showSearch
                        options={tools.map((item) => ({ value: item.name, label: item.name }))}
                      />
                      <Select
                        value={role} onChange={setRole}
                        options={["admin", "approver", "member", "subagent", "worker", "viewer"].map((item) => ({ value: item, label: item }))}
                      />
                      <Input.TextArea value={args} onChange={(e) => setArgs(e.target.value)} autoSize={{ minRows: 1, maxRows: 4 }} className="mono" placeholder="参数 JSON" />
                      <Button type="primary" loading={simBusy} onClick={() => void simulate()}>检查</Button>
                    </div>
                    {sim && (
                      <div className="page-stack" style={{ marginTop: 12, gap: 10 }}>
                        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                          <Chip tone={decisionTone(sim.decision)}>{SIM_LABEL[sim.decision] ?? sim.decision}</Chip>
                          <span className="text-tertiary">{sim.reason || "没有拦截原因"}</span>
                          {sim.policy?.rule && <span>权限规则：<strong>{sim.policy.rule}</strong></span>}
                        </div>
                        <div className="grid-auto-2" style={{ gap: 10 }}>
                          <div>
                            <div className="section-title" style={{ marginBottom: 6 }}>规则判定</div>
                            <JsonText value={sim.hooks} maxHeight={220} />
                          </div>
                          <div>
                            <div className="section-title" style={{ marginBottom: 6 }}>权限判定结果</div>
                            <JsonText value={{ policy: sim.policy, final_args: sim.final_args }} maxHeight={220} />
                          </div>
                        </div>
                      </div>
                    )}
                  </Panel>
                ),
              },
              {
                key: "mcp",
                label: `MCP 服务（${servers.length}）`,
                children: (
                  <div className="page-stack">
                    <Panel title="MCP 服务">
                      <Table size="small" rowKey="id" dataSource={servers} columns={serverColumns} pagination={false} scroll={{ x: 860 }} />
                    </Panel>
                    <Panel title="调用流程">
                      <Table
                        size="small" rowKey="step" dataSource={chain} pagination={false}
                        columns={[
                          { title: "步骤", dataIndex: "step", width: 70, render: (v: string) => <span className="mono" style={{ fontWeight: 600 }}>{v}</span> },
                          { title: "名称", dataIndex: "name", width: 130 },
                          { title: "说明", dataIndex: "detail" },
                        ]}
                      />
                    </Panel>
                  </div>
                ),
              },
              {
                key: "calls",
                label: `最近调用（${calls.length}）`,
                children: (
                  <Panel title="最近工具调用">
                    {calls.length === 0 ? <div className="text-tertiary">暂无工具调用记录</div> : (
                      <Table size="small" rowKey="id" dataSource={calls} columns={callColumns} pagination={{ pageSize: 12, showSizeChanger: false }} scroll={{ x: 940 }} />
                    )}
                  </Panel>
                ),
              },
            ]}
          />
        </div>
      )}

      <Modal
        title={editingServer ? `编辑 MCP 服务：${editingServer}` : "编辑 MCP 服务"}
        open={Boolean(editingServer)}
        onCancel={() => { setEditingServer(null); setMcpForm({ ...EMPTY_MCP }); }}
        onOk={() => void saveServer()}
        confirmLoading={mcpSaving}
        okText="保存"
        width={640}
      >
        <div className="page-stack" style={{ gap: 10 }}>
          <div className="grid-auto-2" style={{ gap: 10 }}>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>名称</div>
              <Input value={mcpForm.name} disabled />
            </div>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>连接方式</div>
              <Select
                style={{ width: "100%" }} value={mcpForm.transport}
                options={[{ value: "stdio", label: "本地进程（stdio）" }, { value: "http", label: "HTTP" }, { value: "sse", label: "SSE" }]}
                onChange={(transport) => setMcpForm({ ...mcpForm, transport })}
              />
            </div>
          </div>
          <div>
            <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>说明</div>
            <Input value={mcpForm.description} onChange={(e) => setMcpForm({ ...mcpForm, description: e.target.value })} />
          </div>
          {mcpForm.transport === "stdio" ? (
            <div className="grid-auto-2" style={{ gap: 10 }}>
              <div>
                <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>启动命令</div>
                <Input value={mcpForm.command} onChange={(e) => setMcpForm({ ...mcpForm, command: e.target.value })} placeholder="例如 python" />
              </div>
              <div>
                <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>启动参数（JSON 数组）</div>
                <Input value={mcpForm.args} onChange={(e) => setMcpForm({ ...mcpForm, args: e.target.value })} placeholder='["server.py"]' />
              </div>
            </div>
          ) : (
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>服务地址</div>
              <Input value={mcpForm.url} onChange={(e) => setMcpForm({ ...mcpForm, url: e.target.value })} placeholder="https://..." />
            </div>
          )}
          <div className="grid-auto-2" style={{ gap: 10 }}>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>环境变量（JSON）</div>
              <Input.TextArea rows={3} className="mono" value={mcpForm.env} onChange={(e) => setMcpForm({ ...mcpForm, env: e.target.value })} />
            </div>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>请求头（JSON）</div>
              <Input.TextArea rows={3} className="mono" value={mcpForm.headers} onChange={(e) => setMcpForm({ ...mcpForm, headers: e.target.value })} />
            </div>
          </div>
          <div>
            <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>允许的工具（逗号分隔，留空表示全部）</div>
            <Input value={mcpForm.tools} onChange={(e) => setMcpForm({ ...mcpForm, tools: e.target.value })} />
          </div>
        </div>
      </Modal>

      <Modal
        title="导入 MCP 配置" open={importing} onCancel={closeImport} onOk={() => void importMcp()}
        confirmLoading={importBusy} okText="开始导入" width={680}
      >
        <div style={{ display: "grid", gap: 12 }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12 }}>
            <span className="text-tertiary">支持 JSON / YAML 与 Claude Desktop 的 {"{mcpServers: {...}}"} 格式，每个服务需包含 command 或 url。</span>
            <Button icon={<UploadOutlined />} onClick={() => fileRef.current?.click()}>选择文件</Button>
            <input ref={fileRef} type="file" accept=".json,.yaml,.yml,.txt" style={{ display: "none" }} onChange={pickImportFile} />
          </div>
          <Input.TextArea
            value={importText} onChange={(e) => setImportText(e.target.value)} autoSize={{ minRows: 12, maxRows: 18 }}
            className="mono" spellCheck={false}
            placeholder={'例如：\n{\n  "mcpServers": {\n    "filesystem": {\n      "command": "npx",\n      "args": ["-y", "@modelcontextprotocol/server-filesystem", "/data"]\n    }\n  }\n}'}
          />
          {importFailed.length > 0 && (
            <div role="alert" style={{ display: "grid", gap: 4, padding: 12, borderRadius: 10, background: "rgba(220, 38, 38, 0.08)", color: "#b91c1c", fontSize: 13 }}>
              <strong>{importFailed.length} 个服务未导入</strong>
              {importFailed.map((item) => <div key={`${item.name}-${item.error}`}>{item.name}：{item.error}</div>)}
            </div>
          )}
        </div>
      </Modal>

      {detail && (
        <div onClick={() => setDetail(null)} style={{ position: "fixed", inset: 0, background: "rgba(0,0,0,0.35)", zIndex: 1000, display: "flex", alignItems: "center", justifyContent: "center" }}>
          <div onClick={(e) => e.stopPropagation()} style={{ width: 640, maxWidth: "92vw", maxHeight: "84vh", overflow: "auto", background: "var(--bg-1, #fff)", borderRadius: 12, padding: 20 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
              <div style={{ fontWeight: 600, fontSize: 15 }} className="mono">{detail.name}</div>
              <Button size="small" onClick={() => setDetail(null)}>关闭</Button>
            </div>
            <div className="page-stack" style={{ gap: 10 }}>
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                <Chip tone={detail.source === "runtime" ? "info" : detail.source === "mcp" ? "purple" : "neutral"}>{SOURCE_LABEL[detail.source] ?? detail.source}</Chip>
                <Chip tone={riskTone(detail.risk)}>{(toolsState.data?.risk_labels?.[detail.risk]) ?? RISK_LABEL[detail.risk] ?? detail.risk}</Chip>
                <span className="text-tertiary">{detail.description}</span>
              </div>
              <div>
                <div className="section-title" style={{ marginBottom: 6 }}>inputSchema</div>
                <JsonText value={detail.input_schema ?? {}} maxHeight={200} />
              </div>
              <div>
                <div className="section-title" style={{ marginBottom: 6 }}>关联技能</div>
                {(detail.skills ?? []).length === 0 ? <div className="text-tertiary">没有技能显式允许该工具</div> : (
                  <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                    {(detail.skills ?? []).map((name: string) => <Chip key={name} tone="info">{name}</Chip>)}
                  </div>
                )}
              </div>
              <div>
                <div className="section-title" style={{ marginBottom: 6 }}>注解与统计</div>
                <JsonText value={{ annotations: detail.annotations, stats: detail.stats }} maxHeight={180} />
              </div>
            </div>
          </div>
        </div>
      )}
    </HarnessPage>
  );
}
