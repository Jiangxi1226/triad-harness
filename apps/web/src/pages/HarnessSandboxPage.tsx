import { useEffect, useState } from "react";
import { Button, Input, Select, Switch, Table } from "antd";
import type { ColumnsType } from "antd/es/table";
import { HARNESS_API, HarnessPage, Panel, StatCards, useHarness, useHarnessWrite } from "../components/HarnessKit";
import { ErrorState } from "../components/States";
import { Chip } from "../components/Tone";
import { useCan } from "../lib/can";

export function HarnessSandboxPage() {
  const can = useCan();
  if (!can("blueprint", "read")) return <div className="page-body"><ErrorState title="没有查看权限" error={new Error("当前角色看不到沙箱环境")} /></div>;
  return <SandboxView canWrite={can("blueprint", "write")} />;
}

function SandboxView({ canWrite }: { canWrite: boolean }) {
  const { data, loading, error, reload } = useHarness<any>(`${HARNESS_API}/sandbox`);
  const { busy, run } = useHarnessWrite();
  const [form, setForm] = useState({ mode: "workspace-write", network_access: false, network_allowlist: "", timeout_s: 300, max_output_kb: 64 });

  useEffect(() => {
    if (data?.config) {
      setForm({
        mode: data.config.mode ?? "workspace-write",
        network_access: Boolean(data.config.network_access),
        network_allowlist: (data.config.network_allowlist ?? []).join("\n"),
        timeout_s: Number(data.config.timeout_s ?? 300),
        max_output_kb: Number(data.config.max_output_kb ?? 64),
      });
    }
  }, [data]);

  const save = async () => {
    const allowlist = form.network_allowlist.split(/[\s,，]+/).map((item) => item.trim()).filter(Boolean);
    const res = await run("save", `${HARNESS_API}/sandbox`, "PUT", {
      mode: form.mode,
      network_access: form.network_access,
      network_allowlist: allowlist,
      timeout_s: Number(form.timeout_s) || 300,
      max_output_kb: Number(form.max_output_kb) || 64,
    }, "沙箱配置已保存");
    if (res) reload();
  };

  const providers: any[] = data?.providers ?? [];
  const toolchains: any[] = data?.toolchains ?? [];
  const workspaces: any[] = data?.workspaces ?? [];

  const providerColumns: ColumnsType<any> = [
    {
      title: "沙箱类型", dataIndex: "name", key: "name",
      render: (v: string, row) => (
        <div>
          <div style={{ fontWeight: 600 }}>{v} <span className="mono text-tertiary" style={{ fontSize: 12 }}>{row.id}</span></div>
          <div className="text-tertiary" style={{ fontSize: 12 }}>{row.note}</div>
        </div>
      ),
    },
    {
      title: "可用", dataIndex: "available", key: "available", width: 90,
      render: (v: boolean) => <Chip tone={v ? "success" : "neutral"}>{v ? "可用" : "不可用"}</Chip>,
    },
  ];

  const chainColumns: ColumnsType<any> = [
    { title: "工具", dataIndex: "name", key: "name", width: 130 },
    { title: "状态", dataIndex: "available", key: "available", width: 90, render: (v: boolean) => <Chip tone={v ? "success" : "neutral"}>{v ? "已安装" : "缺失"}</Chip> },
    { title: "路径", dataIndex: "path", key: "path", render: (v: string) => v ? <span className="mono" style={{ fontSize: 12 }}>{v}</span> : <span className="text-tertiary">-</span> },
    { title: "版本", dataIndex: "version_hint", key: "version_hint", width: 90, render: (v: string) => v || "-" },
  ];

  const workspaceColumns: ColumnsType<any> = [
    {
      title: "工作区", dataIndex: "name", key: "name",
      render: (v: string, row) => (
        <div>
          <div style={{ fontWeight: 600 }}>{v}</div>
          <div className="mono text-tertiary" style={{ fontSize: 12 }}>{row.slug}</div>
        </div>
      ),
    },
    { title: "会话数", dataIndex: "sessions", key: "sessions", width: 90 },
    { title: "技能数", dataIndex: "skill_count", key: "skill_count", width: 90 },
    { title: "说明文件", dataIndex: "has_instructions", key: "has_instructions", width: 90, render: (v: boolean) => <Chip tone={v ? "success" : "neutral"}>{v ? "有" : "无"}</Chip> },
    { title: "目录", dataIndex: "root", key: "root", render: (v: string) => <span className="mono" style={{ fontSize: 12 }}>{v || "-"}</span> },
  ];

  return (
    <HarnessPage
      title="沙箱环境"
      description="设置工作区的文件访问范围、网络访问、命令超时与输出上限，查看本机工具和工作区目录。"
      loading={loading}
      error={error}
      onReload={reload}
      extra={canWrite && <Button size="small" type="primary" loading={busy === "save"} onClick={() => void save()}>保存配置</Button>}
    >
      {!data ? <div className="text-tertiary">加载中…</div> : (
        <div className="page-stack">
          <StatCards items={[
            { label: "沙箱方式", value: data.backend, hint: data.sandbox_available ? "可用" : "不可用" },
            { label: "工作区数", value: workspaces.length },
            { label: "本机工具", value: `${toolchains.filter((t) => t.available).length}/${toolchains.length}`, hint: "已安装 / 共" },
            { label: "工作区目录", value: <span className="path-value" title={data.workspace_root}>{data.workspace_root || "-"}</span> },
          ]} />

          <Panel title="执行约束配置">
            <div className="grid-auto" style={{ gap: 12 }}>
              <div>
                <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>文件访问模式</div>
                <Select
                  style={{ width: "100%" }} value={form.mode} disabled={!canWrite}
                  options={(data.modes ?? []).map((mode: string) => ({ value: mode, label: mode }))}
                  onChange={(mode) => setForm({ ...form, mode })}
                />
              </div>
              <div>
                <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>允许网络访问</div>
                <Switch checked={form.network_access} disabled={!canWrite} onChange={(checked) => setForm({ ...form, network_access: checked })} />
              </div>
              <div style={{ gridColumn: "1 / -1" }}>
                <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>
                  网络域名白名单（每行一个；配置后只放行这些域名，留空则按“允许网络访问”开关全网放行/断网）
                </div>
                <Input.TextArea
                  rows={2} value={form.network_allowlist} disabled={!canWrite}
                  placeholder={"例如：\napi.openai.com\npypi.org"}
                  onChange={(e) => setForm({ ...form, network_allowlist: e.target.value })}
                />
              </div>
              <div>
                <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>命令超时（秒，默认 300）</div>
                <Input type="number" value={form.timeout_s} disabled={!canWrite} onChange={(e) => setForm({ ...form, timeout_s: Number(e.target.value) })} />
              </div>
              <div>
                <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>输出上限（KB，超出截断）</div>
                <Input type="number" value={form.max_output_kb} disabled={!canWrite} onChange={(e) => setForm({ ...form, max_output_kb: Number(e.target.value) })} />
              </div>
            </div>
          </Panel>

          <Panel title="沙箱提供方">
            <Table size="small" rowKey="id" dataSource={providers} columns={providerColumns} pagination={false} />
          </Panel>

          <Panel title="本机工具链">
            <Table size="small" rowKey="id" dataSource={toolchains} columns={chainColumns} pagination={false} />
          </Panel>

          <Panel title={`工作区（${workspaces.length}）`}>
            {workspaces.length === 0 ? <div className="text-tertiary">当前租户还没有工作区</div> : (
              <Table size="small" rowKey="id" dataSource={workspaces} columns={workspaceColumns} pagination={{ pageSize: 10, hideOnSinglePage: true }} scroll={{ x: 760 }} />
            )}
          </Panel>
        </div>
      )}
    </HarnessPage>
  );
}
