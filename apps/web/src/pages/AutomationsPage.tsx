import { useState, type MouseEvent as ReactMouseEvent } from "react";
import { Link } from "react-router-dom";
import { App, Button, Form, Input, Modal, Segmented, Select, Switch, Table, Tooltip } from "antd";
import type { ColumnsType } from "antd/es/table";
import { CopyOutlined, EditOutlined, LinkOutlined, PlayCircleOutlined, PlusOutlined } from "@ant-design/icons";
import { showApiError } from "../api/client";
import {
  useAutomationRuns, useAutomations, useCatalog, useDeleteAutomation, useRunAutomation, useSaveAutomation, useWorkspaces,
} from "../api/queries";
import type { Automation, AutomationBody, Run, Scope } from "../api/types";
import { divider, useContextMenu } from "../components/ContextMenu";
import { EmptyState, ErrorState, PageHeader } from "../components/States";
import { RunStatusTag } from "../components/StatusTags";
import { Chip } from "../components/Tone";
import { useCan } from "../lib/can";
import { copyText } from "../lib/clipboard";
import { formatDateTime, relativeTime, truncate } from "../lib/format";
import { feedback } from "../lib/feedback";
import { useAuthStore } from "../stores/auth";

const SCHEDULE_PRESETS = [
  { label: "不定时", value: "" },
  { label: "每小时", value: "0 * * * *" },
  { label: "每天 09:00", value: "0 9 * * *" },
  { label: "每周一 09:00", value: "0 9 * * 1" },
  { label: "每月 1 日 09:00", value: "0 9 1 * *" },
];
const TRIGGER_LABEL: Record<string, string> = { manual: "手动", schedule: "定时", webhook: "Webhook" };

interface FormValues {
  name: string;
  workspace_id?: string;
  runtime: string;
  scenario: string;
  prompt: string;
  schedule: string;
}

export function AutomationsPage() {
  const can = useCan();
  const canRead = can("automations", "read");
  const canCreate = can("automations", "create");
  const isAdmin = useAuthStore((state) => state.user?.role === "admin");
  // 默认只列自己创建的；管理员可以看全部成员的
  const [scope, setScope] = useState<Scope>("me");
  const list = useAutomations(scope, canRead);
  const catalog = useCatalog();
  const workspaces = useWorkspaces();
  const save = useSaveAutomation();
  const remove = useDeleteAutomation();
  const runNow = useRunAutomation();
  const { modal } = App.useApp();
  const contextMenu = useContextMenu();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<Automation | null>(null);
  const [payloadTarget, setPayloadTarget] = useState<Automation | null>(null);
  const [payload, setPayload] = useState("");
  const [form] = Form.useForm<FormValues>();
  const scheduleValue = Form.useWatch("schedule", form) ?? "";

  const rows = list.data?.automations ?? [];
  const selected = rows.find((item) => item.id === selectedId) ?? rows[0] ?? null;
  const runs = useAutomationRuns(canRead ? (selected?.id ?? null) : null);

  const openEditor = (item?: Automation) => {
    setEditing(item ?? null);
    form.resetFields();
    form.setFieldsValue(
      item
        ? { name: item.name, runtime: item.runtime, scenario: item.scenario, prompt: item.prompt, schedule: item.schedule ?? "" }
        : { name: "", runtime: "openhands", scenario: "main", prompt: "", schedule: "" },
    );
    setOpen(true);
  };
  const submit = async (values: FormValues) => {
    const body: AutomationBody = { name: values.name, runtime: values.runtime, scenario: values.scenario, prompt: values.prompt, schedule: values.schedule.trim() || null };
    if (!editing && values.workspace_id) body.workspace_id = values.workspace_id;
    try {
      const result = await save.mutateAsync({ id: editing?.id, body });
      setSelectedId(result.automation.id);
      feedback.success(editing ? "自动化已更新" : "自动化已创建");
      setOpen(false);
    } catch (error) {
      showApiError(error);
    }
  };
  const patch = async (item: Automation, body: AutomationBody, done: string) => {
    try {
      await save.mutateAsync({ id: item.id, body });
      feedback.success(done);
    } catch (error) {
      showApiError(error);
    }
  };
  const confirmRemove = (item: Automation) => {
    modal.confirm({
      title: `删除自动化「${item.name}」？`,
      content: "它触发过的会话与运行都会保留，只是不再按计划执行。",
      okText: "删除",
      okButtonProps: { danger: true },
      cancelText: "取消",
      onOk: async () => {
        try {
          await remove.mutateAsync(item.id);
          if (selectedId === item.id) setSelectedId(null);
          feedback.success("已删除自动化");
        } catch (error) {
          showApiError(error);
        }
      },
    });
  };
  const fire = async () => {
    if (!payloadTarget) return;
    const text = payload.trim();
    let body: { payload?: unknown } = {};
    if (text) {
      try {
        body = { payload: JSON.parse(text) };
      } catch {
        feedback.error("附带数据不是合法的 JSON，请检查或留空");
        return;
      }
    }
    try {
      const result = await runNow.mutateAsync({ id: payloadTarget.id, body });
      feedback.success(`已触发运行，状态：${result.run.status}`);
      setPayloadTarget(null);
      setPayload("");
    } catch (error) {
      showApiError(error);
    }
  };
  const copyWebhook = (item: Automation) =>
    void copyText(`${window.location.origin}${item.webhook_path}`).then((ok) => (ok ? feedback.success("Webhook 地址已复制") : feedback.error("复制失败")));

  const rowMenu = (event: ReactMouseEvent, item: Automation) => {
    if (!canCreate) return;
    contextMenu.open(event, [
      { key: "run", label: "立即运行", onClick: () => { setPayload(""); setPayloadTarget(item); } },
      divider(),
      { key: "enabled", label: item.enabled ? "停用" : "启用", onClick: () => void patch(item, { enabled: !item.enabled }, item.enabled ? "已停用" : "已启用") },
      { key: "webhook", label: item.webhook_path ? "关闭 Webhook 触发" : "开启 Webhook 触发", onClick: () => void patch(item, { webhook: !item.webhook_path }, item.webhook_path ? "已关闭 Webhook 触发" : "已开启 Webhook 触发") },
      ...(item.webhook_path ? [{ key: "copy", label: "复制 Webhook 地址", onClick: () => copyWebhook(item) }] : []),
      { key: "edit", label: "编辑", onClick: () => openEditor(item) },
      divider(),
      { key: "remove", label: "删除", danger: true, onClick: () => confirmRemove(item) },
    ]);
  };

  const columns: ColumnsType<Automation> = [
    {
      title: "名称",
      dataIndex: "name",
      width: 220,
      render: (name: string, item) => (
        <span>
          <div style={{ fontWeight: 500 }}>{name}</div>
          <div className="text-tertiary" style={{ fontSize: 11 }}>
            {item.scenario_title}
          </div>
        </span>
      ),
    },
    {
      title: "计划",
      key: "schedule",
      width: 170,
      render: (_value: unknown, item) => (
        <span>
          <div>{item.schedule_label}</div>
          {item.enabled && item.next_run_at && <div className="text-tertiary" style={{ fontSize: 11 }}>下次 {formatDateTime(item.next_run_at)}</div>}
        </span>
      ),
    },
    {
      title: "上次运行",
      key: "last",
      width: 180,
      render: (_value: unknown, item) =>
        item.last_run_id ? (
          <span style={{ display: "inline-flex", alignItems: "center", gap: 6, whiteSpace: "nowrap" }}>
            <RunStatusTag status={item.last_status} pulse={false} />
            <Link to={`/runs/${item.last_run_id}`} className="text-tertiary" style={{ fontSize: 11 }}>
              {relativeTime(item.last_run_at)}
            </Link>
          </span>
        ) : (
          <span className="text-tertiary">还没有运行过</span>
        ),
    },
    { title: "已触发", dataIndex: "run_count", width: 90, render: (count: number) => `${count} 次` },
    {
      title: "启用",
      dataIndex: "enabled",
      width: 80,
      render: (enabled: boolean, item) =>
        canCreate ? <Switch size="small" checked={enabled} loading={save.isPending} onChange={() => void patch(item, { enabled: !enabled }, enabled ? "已停用" : "已启用")} aria-label="启用" /> : <Chip tone={enabled ? "success" : "neutral"}>{enabled ? "启用" : "停用"}</Chip>,
    },
    {
      title: "Webhook",
      key: "webhook",
      width: 110,
      render: (_value: unknown, item) =>
        item.webhook_path ? (
          <Tooltip title={`${window.location.origin}${item.webhook_path}`}>
            <Button size="small" type="text" icon={<CopyOutlined />} onClick={() => copyWebhook(item)}>
              已开启
            </Button>
          </Tooltip>
        ) : (
          <span className="text-tertiary">未开启</span>
        ),
    },
    ...(canCreate
      ? [
          {
            title: "",
            key: "actions",
            width: 150,
            render: (_value: unknown, item: Automation) => (
              <span onClick={(event) => event.stopPropagation()} style={{ display: "inline-flex", gap: 2 }}>
                <Tooltip title="立即运行">
                  <Button size="small" type="text" icon={<PlayCircleOutlined />} onClick={() => { setPayload(""); setPayloadTarget(item); }} aria-label="立即运行" />
                </Tooltip>
                <Tooltip title={item.webhook_path ? "关闭 Webhook 触发" : "开启 Webhook 触发"}>
                  <Button size="small" type="text" icon={<LinkOutlined />} onClick={() => void patch(item, { webhook: !item.webhook_path }, item.webhook_path ? "已关闭 Webhook 触发" : "已开启 Webhook 触发")} aria-label="Webhook" />
                </Tooltip>
                <Tooltip title="编辑">
                  <Button size="small" type="text" icon={<EditOutlined />} onClick={() => openEditor(item)} aria-label="编辑" />
                </Tooltip>
              </span>
            ),
          },
        ]
      : []),
  ];
  const runColumns: ColumnsType<Run> = [
    { title: "时间", dataIndex: "created_at", width: 170, render: (value: string | null) => formatDateTime(value) },
    { title: "状态", dataIndex: "status", width: 130, render: (status: string) => <RunStatusTag status={status} pulse={false} /> },
    {
      title: "触发方式",
      key: "trigger",
      width: 100,
      render: (_value: unknown, run: Run) => TRIGGER_LABEL[String((run.meta.automation as { trigger?: string } | undefined)?.trigger)] ?? "-",
    },
    { title: "任务", dataIndex: "input", ellipsis: true, render: (text: string) => truncate(text.split("\n")[0], 80) },
    { title: "", key: "open", width: 60, render: (_value: unknown, run: Run) => <Link to={`/runs/${run.id}`}>查看</Link> },
  ];

  if (!canRead) return <div className="page-body"><ErrorState title="没有权限" error={new Error("当前角色看不到自动化")} /></div>;
  return (
    <div className="page-body">
      <div className="page-stack">
      <PageHeader
        title="自动化"
        description="把固定要做的事交给它：按计划定时执行，或让外部系统通过 Webhook 触发。每次触发都是一个独立的会话，审批、产物与用量与手动发起的运行一致。"
        extra={
          <>
            {isAdmin && (
              <Segmented value={scope} onChange={(value) => setScope(value as Scope)} options={[{ value: "me", label: "我的" }, { value: "all", label: "全部成员" }]} aria-label="查看范围" />
            )}
            {canCreate ? <Button type="primary" icon={<PlusOutlined />} onClick={() => openEditor()}>新建自动化</Button> : null}
          </>
        }
      />
      {list.isError ? (
        <ErrorState title="无法加载自动化" error={list.error} onRetry={() => void list.refetch()} />
      ) : (
        <>
          <section className="panel anim-fade-up">
            <div className="panel-body" style={{ paddingBottom: 0 }}>
              <Table rowKey="id" size="small" loading={list.isLoading} dataSource={rows} columns={columns} scroll={{ x: 1000 }}
                pagination={rows.length > 10 ? { pageSize: 10, size: "small" } : false}
                locale={{ emptyText: scope === "all" ? "还没有成员创建自动化" : "还没有自动化。点「新建自动化」，比如每天 09:00 汇总一次销售数据" }}
                rowClassName={(item: Automation) => (item.id === selected?.id ? "is-selected" : "")}
                onRow={(item: Automation) => ({ onClick: () => setSelectedId(item.id), onContextMenu: (event) => rowMenu(event, item) })} />
            </div>
          </section>
          <section className="panel anim-fade-up">
            <div className="panel-head">
              <span className="panel-head-title">最近运行{selected ? ` · ${selected.name}` : ""}</span>
              {selected?.webhook_path && (
                <span className="text-tertiary" style={{ fontSize: 12 }}>
                  Webhook：以 POST 访问该地址，请求体作为附带数据；带 Idempotency-Key 请求头可防止重复触发
                </span>
              )}
              {selected?.webhook_path && (
                <Button size="small" icon={<CopyOutlined />} onClick={() => copyWebhook(selected)}>复制地址</Button>
              )}
            </div>
            <div className="panel-body">
              {selected ? (
                <Table rowKey="id" size="small" loading={runs.isLoading} dataSource={runs.data?.runs ?? []} columns={runColumns} pagination={false}
                  locale={{ emptyText: "还没有运行记录" }} />
              ) : (
                <EmptyState title="先创建一个自动化" />
              )}
            </div>
          </section>
        </>
      )}
      </div>
      {canCreate && (
        <Modal open={open} title={editing ? `编辑「${editing.name}」` : "新建自动化"} okText="保存" cancelText="取消" confirmLoading={save.isPending}
          onOk={() => form.submit()} onCancel={() => setOpen(false)} destroyOnHidden width={600}>
          <Form<FormValues> form={form} layout="vertical" onFinish={(values) => void submit(values)}>
            <Form.Item name="name" label="名称" rules={[{ required: true, message: "请输入名称" }, { max: 100, message: "最多 100 个字符" }]}>
              <Input placeholder="例如：每日销售汇总" />
            </Form.Item>
            <span style={{ display: "grid", gridTemplateColumns: editing ? "1fr 1fr" : "1fr 1fr 1fr", gap: 12 }}>
              {!editing && (
                <Form.Item name="workspace_id" label="工作区" extra="不选则用默认工作区">
                  <Select allowClear placeholder="默认" aria-label="工作区" options={(workspaces.data?.workspaces ?? []).map((item) => ({ value: item.id, label: item.name }))} />
                </Form.Item>
              )}
              <Form.Item name="scenario" label="场景" rules={[{ required: true, message: "请选择场景" }]}>
                <Select aria-label="场景" options={(catalog.data?.scenarios ?? []).map((item) => ({ value: item.id, label: item.title }))} />
              </Form.Item>
            </span>
            <Form.Item name="prompt" label="任务说明" rules={[{ required: true, message: "请输入任务说明" }, { max: 20000, message: "最多 20000 个字符" }]}
              extra="每次触发后按此内容执行；Webhook 附带的数据会拼在后面">
              <Input.TextArea rows={5} placeholder="例如：汇总工作区里最新的销售数据，生成《每日销售汇总.xlsx》和三句话的结论" />
            </Form.Item>
            <Form.Item name="schedule" label="定时计划" extra="5 段 cron（分 时 日 月 周），例如 0 9 * * * 表示每天 09:00；留空表示只能手动或通过 Webhook 触发">
              <Input placeholder="0 9 * * *" addonBefore={
                <Select
                  value={SCHEDULE_PRESETS.some((item) => item.value === scheduleValue.trim()) ? scheduleValue.trim() : ""}
                  onChange={(value) => form.setFieldValue("schedule", value)}
                  options={SCHEDULE_PRESETS.map((item) => ({ value: item.value, label: item.label }))}
                  style={{ width: 128 }}
                  aria-label="常用计划"
                  popupMatchSelectWidth={false}
                />
              } />
            </Form.Item>
          </Form>
        </Modal>
      )}
      <Modal open={!!payloadTarget} title={`立即运行「${payloadTarget?.name ?? ""}」`} okText="运行" cancelText="取消" confirmLoading={runNow.isPending}
        onOk={() => void fire()} onCancel={() => setPayloadTarget(null)} destroyOnHidden>
        <div className="text-secondary" style={{ marginBottom: 8 }}>可以附带一段数据（JSON，可留空），它会拼在任务说明后面。</div>
        <Input.TextArea rows={5} value={payload} onChange={(event) => setPayload(event.target.value)} placeholder='{"date": "2026-12-03"}' aria-label="附带数据" />
      </Modal>
      {contextMenu.element}
    </div>
  );
}
