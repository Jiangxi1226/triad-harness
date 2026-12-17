import { useState } from "react";
import { Button, Input, InputNumber, Modal, Select, Table } from "antd";
import type { ColumnsType } from "antd/es/table";
import { DeleteOutlined, EditOutlined, PlusOutlined, SearchOutlined } from "@ant-design/icons";
import { Popconfirm } from "antd";
import { request, showApiError } from "../api/client";
import {
  decisionTone, formatTime, HARNESS_API, HarnessPage, Panel, parseJsonInput, StatCards,
  useHarness, useHarnessWrite,
} from "../components/HarnessKit";
import { ErrorState } from "../components/States";
import { Chip } from "../components/Tone";
import { useCan } from "../lib/can";
import { feedback } from "../lib/feedback";

const TYPE_LABEL: Record<string, string> = { semantic: "通用知识", episodic: "过程记录", procedural: "操作经验" };
const TYPE_TONE: Record<string, "info" | "purple" | "success"> = { semantic: "info", episodic: "purple", procedural: "success" };
const LAYER_LABEL: Record<string, string> = {
  L0_profile: "用户画像", L1_atom: "基础要点", L2_event: "事件摘要", L3_episode: "阶段经验", L4_procedure: "固定流程",
};

export function HarnessMemoryPage() {
  const can = useCan();
  if (!can("blueprint", "read")) return <div className="page-body"><ErrorState title="没有查看权限" error={new Error("当前角色看不到记忆库")} /></div>;
  return <MemoryView canWrite={can("blueprint", "write")} />;
}

function MemoryView({ canWrite }: { canWrite: boolean }) {
  const { data, loading, error, reload } = useHarness<any>(`${HARNESS_API}/memory`);
  const { busy, run } = useHarnessWrite();
  const [typeFilter, setTypeFilter] = useState("");
  const [keyword, setKeyword] = useState("");
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [form, setForm] = useState({ content: "", type: "semantic", importance: 0.6, ttl_days: 0, layer: "L1_atom", scope: '{"user": "local-user", "agent": "main"}', structured: "{}" });
  const emptyForm = { content: "", type: "semantic", importance: 0.6, ttl_days: 0, layer: "L1_atom", scope: '{"user": "local-user", "agent": "main"}', structured: "{}" };
  const [query, setQuery] = useState("");
  const [searchTypes, setSearchTypes] = useState<string[]>([]);
  const [searching, setSearching] = useState(false);
  const [searchResult, setSearchResult] = useState<any>(null);

  const memories: any[] = data?.memories ?? [];
  const stats = data?.stats ?? { total: 0, by_type: {}, avg_importance: 0, types: [] };

  const openEdit = (row: any) => {
    setForm({
      content: row.content ?? "",
      type: row.type ?? "semantic",
      importance: Number(row.importance ?? 0.6),
      ttl_days: Number(row.ttl_days ?? 0),
      layer: row.layer ?? "L1_atom",
      scope: JSON.stringify(row.scope ?? {}, null, 2),
      structured: JSON.stringify(row.structured ?? {}, null, 2),
    });
    setEditing(row.id);
  };

  const create = async () => {
    if (!form.content.trim()) {
      feedback.error("记忆内容不能为空");
      return;
    }
    let scope: unknown;
    let structured: unknown;
    try {
      scope = parseJsonInput(form.scope, "适用范围");
      structured = parseJsonInput(form.structured, "结构化数据");
    } catch (err) {
      feedback.error((err as Error).message);
      return;
    }
    const body = {
      content: form.content, type: form.type, importance: Number(form.importance), ttl_days: Number(form.ttl_days) || 0,
      layer: form.layer, scope, structured,
    };
    if (editing) {
      const result = await run("save", `${HARNESS_API}/memory/${encodeURIComponent(editing)}`, "PUT", body, "记忆已更新");
      if (result) {
        setEditing(null);
        setForm(emptyForm);
        reload();
      }
      return;
    }
    const result = await run("create", `${HARNESS_API}/memory`, "POST", body, "记忆已写入");
    if (result) {
      setCreating(false);
      setForm(emptyForm);
      reload();
    }
  };

  const remove = async (id: string) => {
    const result = await run(id, `${HARNESS_API}/memory/${encodeURIComponent(id)}`, "DELETE", undefined, "记忆已删除");
    if (result) reload();
  };

  const search = async () => {
    if (!query.trim()) {
      feedback.error("请输入检索问题");
      return;
    }
    setSearching(true);
    try {
      const res = await request<any>(`${HARNESS_API}/memory/search`, {
        method: "POST", body: { query, types: searchTypes.length ? searchTypes : undefined, k: 6 },
      });
      setSearchResult(res);
    } catch (err) {
      showApiError(err);
    } finally {
      setSearching(false);
    }
  };

  const columns: ColumnsType<any> = [
    {
      title: "记忆内容", dataIndex: "content", key: "content",
      render: (v: string, row) => (
        <div>
          <div style={{ whiteSpace: "pre-wrap", lineHeight: 1.5 }}>{v.length > 220 ? `${v.slice(0, 220)}…` : v}</div>
          <div className="mono text-tertiary" style={{ fontSize: 11, marginTop: 2 }}>{row.id}</div>
        </div>
      ),
    },
    { title: "类型", dataIndex: "type", key: "type", width: 96, render: (v: string) => <Chip tone={TYPE_TONE[v] ?? "neutral"}>{TYPE_LABEL[v] ?? v}</Chip> },
    { title: "层级", dataIndex: "layer", key: "layer", width: 100, render: (v: string) => LAYER_LABEL[v] ?? v },
    {
      title: "重要度", dataIndex: "importance", key: "importance", width: 86,
      render: (v: number) => <span className="mono">{Number(v ?? 0).toFixed(2)}</span>,
    },
    { title: "有效期", dataIndex: "ttl_days", key: "ttl_days", width: 76, render: (v: number) => (v ? `${v} 天` : "长期") },
    { title: "更新时间", dataIndex: "updated_at", key: "updated_at", width: 150, render: (v: string) => formatTime(v) },
    {
      title: "操作", key: "ops", width: 120,
      render: (_: unknown, row) => (
        <div style={{ display: "flex", gap: 2 }}>
          <Button size="small" type="text" icon={<EditOutlined />} disabled={!canWrite} onClick={() => openEdit(row)}>编辑</Button>
          <Popconfirm title="删除这条记忆？" disabled={!canWrite} onConfirm={() => remove(row.id)}>
            <Button size="small" type="text" danger icon={<DeleteOutlined />} disabled={!canWrite || busy === row.id} aria-label="删除" />
          </Popconfirm>
        </div>
      ),
    },
  ];

  const shown = memories.filter((item) => {
    if (typeFilter && item.type !== typeFilter) return false;
    if (keyword.trim() && !String(item.content).toLowerCase().includes(keyword.trim().toLowerCase())) return false;
    return true;
  });

  return (
    <HarnessPage
      title="记忆库"
      description="统一管理长期沉淀的知识与经验，支持检索、编辑与定期清理。"
      loading={loading}
      error={error}
      onReload={reload}
      extra={canWrite && <Button size="small" type="primary" icon={<PlusOutlined />} onClick={() => setCreating(true)}>新增记忆</Button>}
    >
      <div className="page-stack">
        <StatCards items={[
          { label: "记忆总数", value: stats.total ?? memories.length },
          { label: "通用知识", value: stats.by_type?.semantic ?? 0 },
          { label: "过程记录", value: stats.by_type?.episodic ?? 0 },
          { label: "操作经验", value: stats.by_type?.procedural ?? 0, hint: `平均重要度 ${stats.avg_importance ?? 0}` },
        ]} />

        <Panel title="检索测试">
          <div className="page-stack" style={{ gap: 10 }}>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 240px auto", gap: 8 }}>
              <Input value={query} onChange={(e) => setQuery(e.target.value)} onPressEnter={() => void search()} placeholder="输入要查找的内容，例如：Excel 日期格式" />
              <Select
                mode="multiple" allowClear placeholder="按类型过滤（默认全部）" value={searchTypes}
                onChange={(value) => setSearchTypes(value as string[])}
                options={[
                  { value: "semantic", label: "通用知识" },
                  { value: "episodic", label: "过程记录" },
                  { value: "procedural", label: "操作经验" },
                ]}
              />
              <Button type="primary" icon={<SearchOutlined />} loading={searching} onClick={() => void search()}>搜索</Button>
            </div>
            {searchResult && (
              <div className="page-stack" style={{ gap: 8 }}>
                <div className="text-tertiary" style={{ fontSize: 12 }}>
                  共找到 {searchResult.total} 条
                </div>
                {(searchResult.hits ?? []).length === 0 ? <div className="text-tertiary">没有找到相关记忆</div> : (
                  <Table
                    size="small" rowKey="id" pagination={false} dataSource={searchResult.hits}
                    columns={[
                      { title: "相关度", dataIndex: "score", width: 80, render: (v: number) => <Chip tone={decisionTone(v >= 0.5 ? "ok" : "ask")}>{Number(v).toFixed(3)}</Chip> },
                      { title: "类型", dataIndex: "type", width: 96, render: (v: string) => <Chip tone={TYPE_TONE[v] ?? "neutral"}>{TYPE_LABEL[v] ?? v}</Chip> },
                      { title: "内容", dataIndex: "content", render: (v: string) => v.slice(0, 300) },
                      { title: "匹配词", dataIndex: "matched", width: 180, render: (v: string[]) => <span className="mono" style={{ fontSize: 11 }}>{(v ?? []).join(", ") || "-"}</span> },
                    ]}
                  />
                )}
              </div>
            )}
          </div>
        </Panel>

        <Panel
          title={`记忆列表（${shown.length}）`}
          extra={
            <div style={{ display: "flex", gap: 8 }}>
              <Select
                size="small" style={{ width: 130 }} value={typeFilter} onChange={(value) => setTypeFilter(value)}
                options={[{ value: "", label: "全部类型" }, { value: "semantic", label: "通用知识" }, { value: "episodic", label: "过程记录" }, { value: "procedural", label: "操作经验" }]}
              />
              <Input.Search
                size="small" allowClear placeholder="按内容过滤" style={{ width: 180 }}
                onSearch={(value) => setKeyword(value)} onChange={(e) => { if (!e.target.value) setKeyword(""); }}
              />
            </div>
          }
        >
          {shown.length === 0 ? <div className="text-tertiary">还没有记忆，点击右上角「新增记忆」添加一条。</div> : (
            <Table size="small" rowKey="id" dataSource={shown} columns={columns} pagination={{ pageSize: 10, showSizeChanger: false }} scroll={{ x: 820 }} />
          )}
        </Panel>
      </div>

      <Modal
        title={editing ? "编辑记忆" : "新增记忆"}
        open={creating || Boolean(editing)}
        onCancel={() => { setCreating(false); setEditing(null); setForm(emptyForm); }}
        onOk={() => void create()}
        confirmLoading={busy === "create" || busy === "save"}
        okText={editing ? "保存" : "写入"}
        width={620}
        destroyOnClose
      >
        <div className="page-stack" style={{ gap: 10 }}>
          <div>
            <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>记忆内容</div>
            <Input.TextArea rows={4} value={form.content} onChange={(e) => setForm({ ...form, content: e.target.value })} placeholder="记录一条后续会用到的事实、约定或经验" />
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr 1fr", gap: 10 }}>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>类型</div>
              <Select
                style={{ width: "100%" }} value={form.type}
                options={[
                  { value: "semantic", label: "通用知识" },
                  { value: "episodic", label: "过程记录" },
                  { value: "procedural", label: "操作经验" },
                ]}
                onChange={(type) => setForm({ ...form, type })}
              />
            </div>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>层级</div>
              <Select
                style={{ width: "100%" }} value={form.layer}
                options={Object.entries(LAYER_LABEL).map(([value, label]) => ({ value, label }))}
                onChange={(layer) => setForm({ ...form, layer })}
              />
            </div>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>重要度 0–1</div>
              <InputNumber style={{ width: "100%" }} min={0} max={1} step={0.05} value={form.importance} onChange={(value) => setForm({ ...form, importance: Number(value ?? 0.6) })} />
            </div>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>有效期（天，0 为长期）</div>
              <InputNumber style={{ width: "100%" }} min={0} value={form.ttl_days} onChange={(value) => setForm({ ...form, ttl_days: Number(value ?? 0) })} />
            </div>
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>适用范围（JSON）</div>
              <Input.TextArea rows={3} className="mono" value={form.scope} onChange={(e) => setForm({ ...form, scope: e.target.value })} />
            </div>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>结构化数据（JSON）</div>
              <Input.TextArea rows={3} className="mono" value={form.structured} onChange={(e) => setForm({ ...form, structured: e.target.value })} />
            </div>
          </div>
        </div>
      </Modal>
    </HarnessPage>
  );
}
