import { useEffect, useState } from "react";
import { Button, Input, Modal, Switch, Table } from "antd";
import type { ColumnsType } from "antd/es/table";
import { SendOutlined } from "@ant-design/icons";
import { request, showApiError } from "../api/client";
import {
  decisionTone, formatTime, HARNESS_API, HarnessPage, Panel, shortId, StatCards,
  useHarness, useHarnessWrite,
} from "../components/HarnessKit";
import { ErrorState } from "../components/States";
import { Chip } from "../components/Tone";
import { useCan } from "../lib/can";
import { feedback } from "../lib/feedback";

export function HarnessConfigPage() {
  const can = useCan();
  if (!can("blueprint", "read")) return <div className="page-body"><ErrorState title="没有查看权限" error={new Error("当前角色看不到系统配置")} /></div>;
  return <ConfigView canWrite={can("blueprint", "write")} />;
}

function ConfigView({ canWrite }: { canWrite: boolean }) {
  const { data, loading, error, reload } = useHarness<any>(`${HARNESS_API}/config`);
  const { busy, run } = useHarnessWrite();
  const [yamlText, setYamlText] = useState("");
  const [target, setTarget] = useState<any>(null);
  const [text, setText] = useState("请把本月销售数据整理成汇总表并输出到 out/ 目录");
  const [sender, setSender] = useState("webhook-tester");
  const [sending, setSending] = useState(false);
  const [lastInbound, setLastInbound] = useState<any>(null);

  useEffect(() => {
    if (data?.yaml) setYamlText(data.yaml);
  }, [data]);

  const components: any[] = data?.components ?? [];
  const channels: any[] = data?.channels ?? [];
  const messages: any[] = data?.messages ?? [];

  const saveYaml = async () => {
    const res = await run("yaml", `${HARNESS_API}/config`, "PUT", { yaml: yamlText }, "配置已保存");
    if (res) reload();
  };

  const resetConfig = async () => {
    const res = await run("reset", `${HARNESS_API}/config/reset`, "POST", undefined, "配置已恢复默认");
    if (res) reload();
  };

  const toggleChannel = async (channel: any, enabled: boolean) => {
    const res = await run(channel.id, `${HARNESS_API}/channels/${channel.id}`, "PUT", { enabled }, enabled ? "通道已启用" : "通道已停用");
    if (res) reload();
  };

  const sendInbound = async () => {
    if (!target) return;
    if (!text.trim()) {
      feedback.error("消息内容不能为空");
      return;
    }
    setSending(true);
    try {
      const res = await request<any>(`${HARNESS_API}/channels/${target.id}/inbound`, {
        method: "POST", body: { text, user: sender },
      });
      setLastInbound(res);
      feedback.success("已入站并创建运行");
      setTarget(null);
      reload();
    } catch (err) {
      showApiError(err);
    } finally {
      setSending(false);
    }
  };

  const channelColumns: ColumnsType<any> = [
    {
      title: "通道", dataIndex: "name", key: "name",
      render: (v: string, row) => (
        <div>
          <div style={{ fontWeight: 600 }}>{v} <span className="mono text-tertiary" style={{ fontSize: 11 }}>{row.id}</span></div>
          <div className="text-tertiary" style={{ fontSize: 12 }}>{row.description}</div>
        </div>
      ),
    },
    { title: "类型", dataIndex: "kind", key: "kind", width: 92, render: (v: string) => <Chip tone={v === "stream" ? "info" : v === "inbound" ? "purple" : "neutral"}>{v}</Chip> },
    {
      title: "绑定", dataIndex: "bound", key: "bound", width: 80,
      render: (v: boolean) => <Chip tone={v ? "success" : "neutral"}>{v ? "已绑定" : "未绑定"}</Chip>,
    },
    {
      title: "启用", dataIndex: "enabled", key: "enabled", width: 76,
      render: (v: boolean, row) => (
        <Switch
          size="small" checked={v} disabled={!canWrite || busy === row.id || row.id === "web-sse" || row.id === "cli"}
          onChange={(checked) => void toggleChannel(row, checked)}
        />
      ),
    },
    {
      title: "操作", key: "ops", width: 150,
      render: (_: unknown, row) => (
        row.kind !== "stream" && row.enabled
          ? <Button size="small" type="primary" icon={<SendOutlined />} disabled={!canWrite} onClick={() => { setTarget(row); setLastInbound(null); }}>入站测试</Button>
          : <span className="text-tertiary" style={{ fontSize: 12 }}>{row.kind === "stream" ? "流式通道" : "停用"}</span>
      ),
    },
  ];

  const messageColumns: ColumnsType<any> = [
    { title: "时间", dataIndex: "ts", key: "ts", width: 156, render: (v: string) => formatTime(v) },
    { title: "通道", dataIndex: "name", key: "name", width: 90, render: (v: string) => <span className="mono">{v}</span> },
    { title: "方向", dataIndex: "event", key: "event", width: 76, render: (v: string) => <Chip tone={v === "inbound" ? "purple" : "info"}>{v}</Chip> },
    { title: "状态", dataIndex: "decision", key: "decision", width: 78, render: (v: string) => <Chip tone={decisionTone(v)}>{v}</Chip> },
    { title: "发送者", key: "user", width: 110, render: (_: unknown, row) => row.detail?.user || "-" },
    { title: "内容", key: "text", ellipsis: true, render: (_: unknown, row) => row.detail?.text || row.reason },
    { title: "Run", key: "run", width: 90, render: (_: unknown, row) => row.run_id ? <span className="mono" title={row.run_id}>{shortId(row.run_id)}</span> : "-" },
  ];

  return (
    <HarnessPage
      title="系统配置"
      description="查看平台组件状态，编辑或恢复配置文件，管理网页、Webhook 与命令行等消息入口。"
      loading={loading}
      error={error}
      onReload={reload}
    >
      {!data ? <div className="text-tertiary">加载中…</div> : (
        <div className="page-stack">
          <StatCards items={[
            { label: "平台组件", value: components.length },
            { label: "启用入口", value: channels.filter((c) => c.enabled).length, hint: `共 ${channels.length} 个` },
            { label: "入口消息", value: messages.length, hint: "最近 60 条" },
          ]} />

          <Panel title="平台组件">
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
              {components.map((component) => (
                <div key={component.key} style={{ border: "1px solid var(--border-1, #eee)", borderRadius: 10, padding: "10px 12px", display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12 }}>
                  <span style={{ fontWeight: 600 }}>{component.label}</span>
                  <Chip tone="info">{component.current || "-"}</Chip>
                </div>
              ))}
            </div>
          </Panel>

          <Panel
            title="配置文件"
            extra={canWrite && (
              <div style={{ display: "flex", gap: 8 }}>
                <Button size="small" loading={busy === "reset"} onClick={() => void resetConfig()}>恢复默认</Button>
                <Button size="small" type="primary" loading={busy === "yaml"} onClick={() => void saveYaml()}>保存配置</Button>
              </div>
            )}
          >
            <Input.TextArea
              rows={18} className="mono" value={yamlText} disabled={!canWrite}
              onChange={(e) => setYamlText(e.target.value)}
              style={{ fontSize: 12, lineHeight: 1.55 }}
            />
          </Panel>

          <Panel title={`消息入口（${channels.length}）`}>
            <Table size="small" rowKey="id" dataSource={channels} columns={channelColumns} pagination={false} scroll={{ x: 800 }} />
          </Panel>

          {lastInbound && (
            <Panel title="最近一次入站结果" extra={<Button size="small" onClick={() => setLastInbound(null)}>收起</Button>}>
              <div className="page-stack" style={{ gap: 8 }}>
                <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                  <Chip tone="success">已创建运行</Chip>
                  <span className="text-tertiary">会话 {shortId(lastInbound.session_id)} · 任务 {shortId(lastInbound.run?.id)}</span>
                </div>
              </div>
            </Panel>
          )}

          <Panel title="入口消息">
            {messages.length === 0 ? <div className="text-tertiary">暂无通道消息</div> : (
              <Table size="small" rowKey="id" dataSource={messages} columns={messageColumns} pagination={{ pageSize: 10, showSizeChanger: false }} scroll={{ x: 820 }} />
            )}
          </Panel>
        </div>
      )}

      <Modal
        title={target ? `入口测试 · ${target.name}` : "入口测试"}
        open={Boolean(target)}
        onCancel={() => setTarget(null)}
        onOk={() => void sendInbound()}
        confirmLoading={sending}
        okText="发送并创建任务"
        width={560}
        destroyOnClose
      >
        <div className="page-stack" style={{ gap: 10 }}>
          <div>
            <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>发送者</div>
            <Input value={sender} onChange={(e) => setSender(e.target.value)} />
          </div>
          <div>
            <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>消息内容</div>
            <Input.TextArea rows={4} value={text} onChange={(e) => setText(e.target.value)} />
          </div>
        </div>
      </Modal>
    </HarnessPage>
  );
}
