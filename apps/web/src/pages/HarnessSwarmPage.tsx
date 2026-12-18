import { useEffect, useState } from "react";
import { Button, Input, InputNumber, Select, Switch, Table } from "antd";
import type { ColumnsType } from "antd/es/table";
import { formatTime, HARNESS_API, HarnessPage, JsonText, Panel, shortId, StatCards, useHarness, useHarnessWrite } from "../components/HarnessKit";
import { ErrorState } from "../components/States";
import { Chip } from "../components/Tone";
import { useCan } from "../lib/can";

export function HarnessSwarmPage() {
  const can = useCan();
  if (!can("blueprint", "read")) return <div className="page-body"><ErrorState title="没有查看权限" error={new Error("当前角色看不到多代理协作")} /></div>;
  return <SwarmView canWrite={can("blueprint", "write")} />;
}

function SwarmView({ canWrite }: { canWrite: boolean }) {
  const { data, loading, error, reload } = useHarness<any>(`${HARNESS_API}/swarm`);
  const { busy, run } = useHarnessWrite();
  const [config, setConfig] = useState<any>({
    enabled: true, max_depth: 3, max_concurrent: 4, read_only_subagents: true,
    context_isolation: "isolated", model_policy: "inherit", timeout_s: 300,
  });
  const [detail, setDetail] = useState<any>(null);

  useEffect(() => {
    if (data?.config) setConfig({ ...data.config });
  }, [data]);

  const save = async () => {
    const res = await run("save", `${HARNESS_API}/swarm`, "PUT", config, "多代理配置已保存");
    if (res) reload();
  };

  const events: any[] = data?.events ?? [];
  const byAgent: Record<string, number> = data?.by_agent ?? {};

  const columns: ColumnsType<any> = [
    { title: "时间", dataIndex: "ts", key: "ts", width: 150, render: (v: number) => formatTime(v) },
    {
      title: "事件", dataIndex: "kind", key: "kind", width: 140,
      render: (v: string) => <Chip tone={v.includes("error") || v.includes("fail") ? "error" : "purple"}>{v}</Chip>,
    },
    { title: "子代理", dataIndex: "agent", key: "agent", width: 130, render: (v: string) => <span className="mono">{v}</span> },
    { title: "标题", dataIndex: "title", key: "title", ellipsis: true },
    { title: "运行", dataIndex: "run_id", key: "run_id", width: 100, render: (v: string) => <span className="mono" title={v}>{shortId(v)}</span> },
  ];

  return (
    <HarnessPage
      title="多代理协作"
      description="配置子代理的派生限制（深度、并发、只读、上下文隔离、模型与超时），并查看执行过程中的子代理记录。"
      loading={loading}
      error={error}
      onReload={reload}
      extra={canWrite && <Button size="small" type="primary" loading={busy === "save"} onClick={() => void save()}>保存配置</Button>}
    >
      <div className="page-stack">
        <StatCards items={[
          { label: "子代理记录", value: data?.total ?? events.length, hint: "最近 80 条" },
          { label: "参与代理数", value: Object.keys(byAgent).length },
          { label: "最大深度", value: config.max_depth },
          { label: "最大并发", value: config.max_concurrent },
        ]} />

        <Panel title="派生约束配置">
          <div className="grid-auto" style={{ gap: 12 }}>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>启用子代理</div>
              <Switch checked={Boolean(config.enabled)} disabled={!canWrite} onChange={(v) => setConfig({ ...config, enabled: v })} />
            </div>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>子代理只读</div>
              <Switch checked={Boolean(config.read_only_subagents)} disabled={!canWrite} onChange={(v) => setConfig({ ...config, read_only_subagents: v })} />
            </div>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>最大派生深度</div>
              <InputNumber style={{ width: "100%" }} min={1} max={64} value={config.max_depth} disabled={!canWrite} onChange={(v) => setConfig({ ...config, max_depth: Number(v ?? 1) })} />
            </div>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>最大并发</div>
              <InputNumber style={{ width: "100%" }} min={1} max={64} value={config.max_concurrent} disabled={!canWrite} onChange={(v) => setConfig({ ...config, max_concurrent: Number(v ?? 1) })} />
            </div>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>上下文隔离</div>
              <Select
                style={{ width: "100%" }} value={config.context_isolation} disabled={!canWrite}
                options={[
                  { value: "isolated", label: "各自独立（不注入主任务上下文）" },
                  { value: "shared", label: "共享上下文（注入主任务与计划摘要）" },
                  { value: "summary", label: "仅传摘要（注入主任务与计划摘要）" },
                ]}
                onChange={(context_isolation) => setConfig({ ...config, context_isolation })}
              />
            </div>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>模型策略</div>
              <Select
                style={{ width: "100%" }} value={config.model_policy} disabled={!canWrite}
                options={[
                  { value: "inherit", label: "跟随主对话" },
                  { value: "cheap", label: "经济（PLATFORM_SUBAGENT_MODEL_CHEAP，未配置回退主模型）" },
                  { value: "strong", label: "高性能（PLATFORM_SUBAGENT_MODEL_STRONG，未配置回退主模型）" },
                  { value: "fixed", label: "固定模型（主模型）" },
                ]}
                onChange={(model_policy) => setConfig({ ...config, model_policy })}
              />
            </div>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>子代理单次超时（秒，超时自动中断）</div>
              <InputNumber style={{ width: "100%" }} min={1} max={3600} value={config.timeout_s} disabled={!canWrite} onChange={(v) => setConfig({ ...config, timeout_s: Number(v ?? 60) })} />
            </div>
            <div>
              <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>按代理统计</div>
              <Input readOnly value={Object.entries(byAgent).map(([name, count]) => `${name}:${count}`).join(" · ") || "-"} />
            </div>
          </div>
        </Panel>

        <Panel title={`子代理记录（${events.length}）`}>
          {events.length === 0 ? <div className="text-tertiary">暂无记录，执行中派生代理后会显示在这里。</div> : (
            <Table
              size="small" rowKey="id" dataSource={events} columns={columns}
              pagination={{ pageSize: 10, showSizeChanger: false }} scroll={{ x: 760 }}
              onRow={(row) => ({ onClick: () => setDetail(row), style: { cursor: "pointer" } })}
            />
          )}
        </Panel>

        {detail && (
          <Panel title={`事件详情 · ${detail.kind}`} extra={<Button size="small" onClick={() => setDetail(null)}>收起</Button>}>
            <div className="page-stack" style={{ gap: 8 }}>
              <div className="text-tertiary" style={{ fontSize: 12 }}>{formatTime(detail.ts)} · agent {detail.agent} · run {detail.run_id}</div>
              <div style={{ fontWeight: 600 }}>{detail.title}</div>
              <JsonText value={{ body: detail.body, data: detail.data }} maxHeight={240} />
            </div>
          </Panel>
        )}
      </div>
    </HarnessPage>
  );
}
