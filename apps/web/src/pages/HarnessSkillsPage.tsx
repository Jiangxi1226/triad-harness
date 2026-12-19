import { useRef, useState } from "react";
import type { ChangeEvent } from "react";
import { Button, Input, Modal, Segmented, Select, Switch, Table } from "antd";
import type { ColumnsType } from "antd/es/table";
import { EditOutlined, ImportOutlined, PlusOutlined, UploadOutlined } from "@ant-design/icons";
import { request, showApiError } from "../api/client";
import {
  HARNESS_API, HarnessPage, JsonText, Panel, parseJsonInput, StatCards, useHarness, useHarnessWrite,
} from "../components/HarnessKit";
import { ErrorState } from "../components/States";
import { Chip } from "../components/Tone";
import { useCan } from "../lib/can";
import { feedback } from "../lib/feedback";

const SOURCE_LABEL: Record<string, string> = { builtin: "内置", custom: "自定义" };
const MCP_STATUS: Record<string, { label: string; tone: "success" | "warning" | "error" | "neutral" }> = {
  ok: { label: "可用", tone: "success" },
  disabled: { label: "已停用", tone: "neutral" },
  unavailable: { label: "不可用", tone: "warning" },
  missing: { label: "未找到", tone: "error" },
};

export function HarnessSkillsPage() {
  const can = useCan();
  if (!can("blueprint", "read")) return <div className="page-body"><ErrorState title="没有查看权限" error={new Error("当前角色看不到技能库")} /></div>;
  return <SkillsView canWrite={can("blueprint", "write")} />;
}

function SkillsView({ canWrite }: { canWrite: boolean }) {
  const { data, loading, error, reload } = useHarness<any>(`${HARNESS_API}/skills`);
  const mcpState = useHarness<any>(`${HARNESS_API}/mcp`);
  const { busy, run } = useHarnessWrite();
  const [filter, setFilter] = useState("all");
  const [detail, setDetail] = useState<any>(null);
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [form, setForm] = useState({ name: "", description: "", version: "1.0.0", tags: "", allowed_tools: "", mcp_servers: "", content: "", files: "{}" });
  const mcpServers: any[] = mcpState.data?.servers ?? [];
  const [importing, setImporting] = useState(false);
  const [importText, setImportText] = useState("");
  const [importBusy, setImportBusy] = useState(false);
  const [importFailed, setImportFailed] = useState<{ name: string; error: string }[]>([]);
  const fileRef = useRef<HTMLInputElement>(null);

  const skills: any[] = data?.skills ?? [];
  const shown = skills.filter((skill) => {
    if (filter === "all") return true;
    if (filter === "workspace") return String(skill.source).startsWith("workspace:");
    return skill.source === filter;
  });

  const openDetail = async (name: string) => {
    try {
      const res = await request<any>(`${HARNESS_API}/skills/${encodeURIComponent(name)}`);
      setDetail(res.skill);
    } catch (err) {
      showApiError(err);
    }
  };

  const openEdit = async (skill: any) => {
    try {
      const res = await request<any>(`${HARNESS_API}/skills/${encodeURIComponent(skill.name)}`);
      const detail = res.skill ?? {};
      setForm({
        name: skill.name,
        description: detail.description ?? "",
        version: detail.version ?? "1.0.0",
        tags: (detail.tags ?? []).join(", "),
        allowed_tools: (detail.allowed_tools ?? []).join(", "),
        mcp_servers: (detail.mcp_servers ?? []).join(", "),
        content: detail.content ?? "",
        files: JSON.stringify(detail.files ?? {}, null, 2),
      });
      setEditing(skill.name);
    } catch (err) {
      showApiError(err);
    }
  };

  const saveSkill = async () => {
    let files: unknown;
    try {
      files = parseJsonInput(form.files, "附加文件");
    } catch (err) {
      feedback.error((err as Error).message);
      return;
    }
    const body = {
      description: form.description, version: form.version, content: form.content, files,
      tags: form.tags.split(",").map((s) => s.trim()).filter(Boolean),
      allowed_tools: form.allowed_tools.split(",").map((s) => s.trim()).filter(Boolean),
      mcp_servers: form.mcp_servers.split(",").map((s) => s.trim()).filter(Boolean),
    };
    if (editing) {
      const result = await run("save", `${HARNESS_API}/skills/${encodeURIComponent(editing)}`, "PUT", body, "技能已更新");
      if (result) {
        setEditing(null);
        setForm({ name: "", description: "", version: "1.0.0", tags: "", allowed_tools: "", mcp_servers: "", content: "", files: "{}" });
        reload();
      }
      return;
    }
    const result = await run("create", `${HARNESS_API}/skills`, "POST", { name: form.name, ...body }, "技能已创建");
    if (result) {
      setCreating(false);
      setForm({ name: "", description: "", version: "1.0.0", tags: "", allowed_tools: "", mcp_servers: "", content: "", files: "{}" });
      reload();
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

  const importSkills = async () => {
    if (!importText.trim()) {
      feedback.error("请粘贴配置内容或选择配置文件");
      return;
    }
    setImportBusy(true);
    setImportFailed([]);
    try {
      const res = await request<any>(`${HARNESS_API}/skills/import`, { method: "POST", body: { text: importText } });
      const created: string[] = res.created ?? [];
      const failed: { name: string; error: string }[] = res.failed ?? [];
      setImportFailed(failed);
      if (created.length && !failed.length) feedback.success(`已导入 ${created.length} 个技能`);
      else if (created.length) feedback.success(`已导入 ${created.length} 个，${failed.length} 个未通过`);
      else feedback.error(failed[0]?.error || "没有导入任何技能");
      if (created.length) {
        reload();
        if (!failed.length) {
          setImporting(false);
          setImportText("");
        }
      }
    } catch (err) {
      showApiError(err);
    } finally {
      setImportBusy(false);
    }
  };

  const closeImport = () => {
    setImporting(false);
    setImportText("");
    setImportFailed([]);
  };

  const toggle = async (skill: any, enabled: boolean) => {
    const result = await run(skill.name, `${HARNESS_API}/skills/${encodeURIComponent(skill.name)}`, "PUT", { enabled }, enabled ? "技能已启用" : "技能已停用");
    if (result) reload();
  };

  const columns: ColumnsType<any> = [
    {
      title: "技能", dataIndex: "name", width: 230,
      render: (v: string, row) => (
        <div>
          <div style={{ fontWeight: 600 }}>{v} <span className="text-tertiary" style={{ fontSize: 11 }}>v{row.version || "-"}</span></div>
          <div className="text-tertiary" style={{ fontSize: 12 }}>{row.description}</div>
        </div>
      ),
    },
    {
      title: "来源", dataIndex: "source", width: 130,
      render: (v: string) => <Chip tone={v === "custom" ? "purple" : String(v).startsWith("workspace") ? "info" : "neutral"}>{SOURCE_LABEL[v] ?? (String(v).startsWith("workspace") ? "工作区" : v)}</Chip>,
    },
    {
      title: "内容组成", width: 210,
      render: (_: unknown, row) => (
        <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
          <Chip tone="success">说明</Chip>
          <Chip tone={row.levels?.l2 ? "success" : "neutral"}>正文</Chip>
          <Chip tone={row.levels?.l3 ? "info" : "neutral"}>参考 {row.levels?.l3 ?? 0}</Chip>
          <Chip tone={row.levels?.l4 ? "warning" : "neutral"}>脚本 {row.levels?.l4 ?? 0}</Chip>
        </div>
      ),
    },
    {
      title: "MCP 协同", width: 170,
      render: (_: unknown, row) => {
        const links: any[] = row.mcp_links ?? [];
        if (!links.length) return <span className="text-tertiary">未关联</span>;
        return (
          <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
            {links.slice(0, 3).map((link) => {
              const meta = MCP_STATUS[link.status] ?? { label: link.status || "-", tone: "neutral" as const };
              return (
                <Chip key={link.id} tone={meta.tone}>
                  <span title={meta.label}>{link.id}</span>
                </Chip>
              );
            })}
            {links.length > 3 && <span className="text-tertiary">+{links.length - 3}</span>}
          </div>
        );
      },
    },
    { title: "标签", dataIndex: "tags", width: 150, render: (v: string[]) => (v ?? []).slice(0, 3).map((tag) => <Chip key={tag}>{tag}</Chip>) },
    {
      title: "启用", width: 64,
      render: (_: unknown, row) => <Switch size="small" checked={row.enabled} disabled={!canWrite || busy === row.name} onChange={(checked) => void toggle(row, checked)} />,
    },
    {
      title: "操作", width: 200,
      render: (_: unknown, row) => (
        <div style={{ display: "flex", gap: 2 }}>
          <Button size="small" type="text" onClick={() => void openDetail(row.name)}>查看</Button>
          {row.source === "custom" && (
            <>
              <Button size="small" type="text" icon={<EditOutlined />} disabled={!canWrite} onClick={() => void openEdit(row)}>编辑</Button>
              <Button size="small" type="text" danger disabled={!canWrite} onClick={async () => {
                const result = await run(row.name, `${HARNESS_API}/skills/${encodeURIComponent(row.name)}`, "DELETE", undefined, "技能已删除");
                if (result) reload();
              }}>删除</Button>
            </>
          )}
        </div>
      ),
    },
  ];

  return (
    <HarnessPage
      title="技能库"
      description="管理内置、工作区与自定义技能，可随时启停或调整内容。"
      loading={loading}
      error={error}
      onReload={reload}
      extra={canWrite && (
        <div style={{ display: "flex", gap: 8 }}>
          <Button icon={<ImportOutlined />} onClick={() => setImporting(true)}>导入配置</Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreating(true)}>新建技能</Button>
        </div>
      )}
    >
      {!data ? <div className="text-tertiary">加载中…</div> : (
        <>
          <StatCards items={[
            { label: "技能总数", value: data.total ?? skills.length },
            { label: "已启用", value: data.enabled ?? 0 },
            { label: "自定义", value: data.custom ?? 0 },
            { label: "已关联 MCP", value: data.mcp_bound ?? skills.filter((skill) => (skill.mcp_servers ?? []).length > 0).length },
          ]} />

          <Panel
            title="技能列表"
            extra={
              <Segmented
                size="small" value={filter} onChange={(value) => setFilter(String(value))}
                options={[
                  { value: "all", label: "全部" }, { value: "builtin", label: "内置" },
                  { value: "workspace", label: "工作区" }, { value: "custom", label: "自定义" },
                ]}
              />
            }
          >
            <Table size="small" rowKey="name" dataSource={shown} columns={columns} pagination={{ pageSize: 12, showSizeChanger: false }} scroll={{ x: 900 }} />
          </Panel>

          <Modal title={`技能详情：${detail?.name ?? ""}`} open={Boolean(detail)} onCancel={() => setDetail(null)} footer={null} width={760}>
            {detail && (
              <div style={{ display: "grid", gap: 12 }}>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
                  <Chip tone="info">{detail.source}</Chip>
                  <span className="text-tertiary">v{detail.version || "-"}</span>
                  {(detail.allowed_tools ?? []).map((item: string) => <Chip key={item} tone="warning">{item}</Chip>)}
                </div>
                <div className="text-tertiary" style={{ fontSize: 12 }}>{detail.description}</div>
                <div>
                  <div className="section-title">MCP 协同</div>
                  {(detail.mcp_links ?? []).length === 0 ? <div className="text-tertiary">未绑定 MCP 服务</div> : (
                    <div style={{ display: "grid", gap: 6 }}>
                      {(detail.mcp_links ?? []).map((link: any) => {
                        const meta = MCP_STATUS[link.status] ?? { label: link.status || "-", tone: "neutral" as const };
                        const tools: string[] = link.skill_tools?.length ? link.skill_tools : (link.tools ?? []);
                        return (
                          <div key={link.id} style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                            <Chip tone={meta.tone}>{link.id} · {meta.label}</Chip>
                            <span className="text-tertiary" style={{ fontSize: 12 }}>
                              {tools.length ? `工具：${tools.join(", ")}` : "不限定工具"}
                            </span>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
                <div>
                  <div className="section-title">技能正文（SKILL.md）</div>
                  <JsonText value={detail.content || "（空）"} maxHeight={220} />
                </div>
                <div>
                  <div className="section-title">附加文件</div>
                  {Object.keys(detail.files ?? {}).length === 0 ? <div className="text-tertiary">无附加文件</div> : (
                    <Table
                      size="small" pagination={false} rowKey="name"
                      dataSource={Object.entries(detail.files ?? {}).map(([name, content]) => ({ name, content: String(content) }))}
                      columns={[
                        { title: "文件", dataIndex: "name", width: 200, render: (v: string) => <span className="mono" style={{ fontSize: 12 }}>{v}</span> },
                        { title: "类型", width: 80, render: (_: unknown, row) => <Chip tone={row.name.startsWith("scripts/") ? "warning" : "info"}>{row.name.startsWith("scripts/") ? "脚本" : "参考"}</Chip> },
                        { title: "内容预览", dataIndex: "content", render: (v: string) => <span className="mono" style={{ fontSize: 12 }}>{v.slice(0, 120)}</span> },
                      ]}
                    />
                  )}
                </div>
              </div>
            )}
          </Modal>

          <Modal
            title="导入技能配置" open={importing} onCancel={closeImport} onOk={() => void importSkills()}
            confirmLoading={importBusy} okText="开始导入" width={680}
          >
            <div style={{ display: "grid", gap: 12 }}>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12 }}>
                <span className="text-tertiary">支持 JSON / YAML，可粘贴内容或选择文件；单条、多条或 {"{skills: [...]}"} 格式均可。</span>
                <Button icon={<UploadOutlined />} onClick={() => fileRef.current?.click()}>选择文件</Button>
                <input ref={fileRef} type="file" accept=".json,.yaml,.yml,.txt" style={{ display: "none" }} onChange={pickImportFile} />
              </div>
              <Input.TextArea
                value={importText} onChange={(e) => setImportText(e.target.value)} autoSize={{ minRows: 12, maxRows: 18 }}
                className="mono" spellCheck={false}
                placeholder={'例如：\n- name: report-writer\n  description: 按模板生成周报\n  content: |\n    # 周报写作\n    ...'}
              />
              {importFailed.length > 0 && (
                <div role="alert" style={{ display: "grid", gap: 4, padding: 12, borderRadius: 10, background: "rgba(220, 38, 38, 0.08)", color: "#b91c1c", fontSize: 13 }}>
                  <strong>{importFailed.length} 个技能未导入</strong>
                  {importFailed.map((item) => <div key={`${item.name}-${item.error}`}>{item.name}：{item.error}</div>)}
                </div>
              )}
            </div>
          </Modal>

          <Modal
            title={editing ? `编辑技能：${editing}` : "新建自定义技能"}
            open={creating || Boolean(editing)}
            onCancel={() => {
              setCreating(false);
              setEditing(null);
              setForm({ name: "", description: "", version: "1.0.0", tags: "", allowed_tools: "", mcp_servers: "", content: "", files: "{}" });
            }}
            onOk={() => void saveSkill()}
            confirmLoading={busy === "create" || busy === "save"}
            okText={editing ? "保存" : "创建"}
            width={640}
          >
            <div style={{ display: "grid", gap: 10 }}>
              <div className="grid-auto-2" style={{ gap: 8 }}>
                <Input addonBefore="名称" value={form.name} disabled={Boolean(editing)} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="小写字母/数字/连字符" />
                <Input addonBefore="版本" value={form.version} onChange={(e) => setForm({ ...form, version: e.target.value })} />
              </div>
              <Input addonBefore="说明" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} placeholder="一句话说明技能用途" />
              <div className="grid-auto-2" style={{ gap: 8 }}>
                <Input addonBefore="标签" value={form.tags} onChange={(e) => setForm({ ...form, tags: e.target.value })} placeholder="逗号分隔" />
                <Input addonBefore="工具" value={form.allowed_tools} onChange={(e) => setForm({ ...form, allowed_tools: e.target.value })} placeholder="可选，逗号分隔，如 office.read_sheet" />
              </div>
              <div>
                <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>关联 MCP 服务（可多选；工具列中写 office.xxx 等限定名可收窄该服务的允许工具）</div>
                <Select
                  mode="tags" style={{ width: "100%" }} placeholder="选择或输入 MCP 服务 id，如 office、corp、filesystem"
                  value={form.mcp_servers.split(",").map((s) => s.trim()).filter(Boolean)}
                  onChange={(values) => setForm({ ...form, mcp_servers: values.join(", ") })}
                  options={mcpServers.map((server) => ({ value: server.id, label: `${server.id} · ${server.name ?? ""}` }))}
                />
              </div>
              <Input.TextArea value={form.content} onChange={(e) => setForm({ ...form, content: e.target.value })} autoSize={{ minRows: 5 }} placeholder="技能正文（SKILL.md）" />
              <Input.TextArea value={form.files} onChange={(e) => setForm({ ...form, files: e.target.value })} autoSize={{ minRows: 2 }} placeholder='附加文件 JSON，如 {"references/guide.md": "..."}' />
            </div>
          </Modal>
        </>
      )}
    </HarnessPage>
  );
}
