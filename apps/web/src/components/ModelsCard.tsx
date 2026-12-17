import { useMemo, useState, type MouseEvent as ReactMouseEvent } from "react";
import { App, AutoComplete, Button, Form, Input, InputNumber, Modal, Select, Switch, Table, Tooltip } from "antd";
import type { ColumnsType } from "antd/es/table";
import { CheckCircleFilled, CloseCircleFilled, CopyOutlined, EditOutlined, FolderOutlined, PlusOutlined, RightOutlined, StarFilled, StarOutlined, ThunderboltOutlined } from "@ant-design/icons";
import { showApiError } from "../api/client";
import { useCreateModel, useDeleteModel, useModels, useTestModel, useUpdateModel } from "../api/queries";
import type { ModelProfile, ModelProfileBody, ModelProtocol } from "../api/types";
import { divider, useContextMenu } from "./ContextMenu";
import { formatFactor } from "./ModelSelect";
import { ErrorState } from "./States";
import { Chip } from "./Tone";
import { useCan } from "../lib/can";
import { formatDateTime } from "../lib/format";
import { feedback } from "../lib/feedback";

interface FormValues {
  name: string;
  protocol: ModelProtocol;
  base_url: string;
  model: string;
  api_key?: string;
  inherit_key_from?: string;
  group_name?: string;
  price_input_per_1m: number;
  price_output_per_1m: number;
  is_default: boolean;
}

const PROTOCOL_OPTIONS = [{ value: "anthropic", label: "Anthropic 兼容" }, { value: "openai", label: "OpenAI 兼容" }];
// 预填接口地址、协议与分组；模型 ID 由管理员按服务商当前提供的填写。百炼按业务空间分组，由管理员自己填
const PROVIDER_PRESETS = [
  { key: "deepseek", label: "DeepSeek", protocol: "anthropic" as ModelProtocol, base_url: "https://api.deepseek.com/anthropic", group: "DeepSeek 官方" },
  { key: "aliyun", label: "阿里云百炼", protocol: "openai" as ModelProtocol, base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1", group: "" },
  { key: "zhipu", label: "智谱", protocol: "openai" as ModelProtocol, base_url: "https://open.bigmodel.cn/api/paas/v4", group: "智谱官方" },
  { key: "openai", label: "OpenAI", protocol: "openai" as ModelProtocol, base_url: "https://api.openai.com/v1", group: "OpenAI 官方" },
];

export function ModelsCard() {
  const canManage = useCan()("models", "manage");
  const models = useModels(true);
  const create = useCreateModel();
  const update = useUpdateModel();
  const remove = useDeleteModel();
  const test = useTestModel();
  const { modal } = App.useApp();
  const contextMenu = useContextMenu();
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<ModelProfile | null>(null);
  const [form] = Form.useForm<FormValues>();

  const blank: FormValues = { name: "", protocol: "anthropic", base_url: "", model: "", group_name: "", price_input_per_1m: 0, price_output_per_1m: 0, is_default: false };
  const openCreate = (source?: ModelProfile) => {
    setEditing(null);
    form.resetFields();
    form.setFieldsValue(
      source
        ? { name: `${source.name} 副本`, protocol: source.protocol, base_url: source.base_url, model: source.model, inherit_key_from: source.id,
            group_name: source.group_name ?? "", price_input_per_1m: source.price_input_per_1m, price_output_per_1m: source.price_output_per_1m, is_default: false }
        : blank,
    );
    setOpen(true);
  };
  const openEdit = (item: ModelProfile) => {
    setEditing(item);
    form.resetFields();
    form.setFieldsValue({ name: item.name, protocol: item.protocol, base_url: item.base_url, model: item.model, api_key: "", group_name: item.group_name ?? "",
      price_input_per_1m: item.price_input_per_1m, price_output_per_1m: item.price_output_per_1m, is_default: item.is_default });
    setOpen(true);
  };

  const runTest = async (values: FormValues, saved?: ModelProfile) => {
    const body: ModelProfileBody & { id?: string } = saved && !values.api_key
      ? { id: saved.id }
      : { ...(saved ? { id: saved.id } : {}), protocol: values.protocol, base_url: values.base_url, model: values.model, api_key: values.api_key };
    try {
      const result = await test.mutateAsync(body).then((data) => data.result);
      if (result.ok) feedback.success(`连接成功（${result.latency_ms} ms）：${result.message}`);
      else feedback.error(`连接失败：${result.message}`);
    } catch (error) {
      showApiError(error);
    }
  };

  const submit = async (values: FormValues) => {
    const base = { name: values.name, protocol: values.protocol, base_url: values.base_url, model: values.model,
      group_name: values.group_name?.trim() || null, price_input_per_1m: values.price_input_per_1m ?? 0, price_output_per_1m: values.price_output_per_1m ?? 0 };
    const body: ModelProfileBody = editing
      ? { ...base, is_default: values.is_default, ...(values.api_key ? { api_key: values.api_key } : {}) }
      : { ...base, is_default: values.is_default, ...(values.api_key ? { api_key: values.api_key } : { inherit_key_from: values.inherit_key_from }) };
    try {
      if (editing) await update.mutateAsync({ id: editing.id, body });
      else await create.mutateAsync(body);
      feedback.success(editing ? "模型配置已更新" : "模型已添加，可在输入区切换使用");
      setOpen(false);
    } catch (error) {
      showApiError(error);
    }
  };

  const toggleDefault = async (item: ModelProfile) => {
    try {
      await update.mutateAsync({ id: item.id, body: { is_default: !item.is_default } });
      feedback.success(item.is_default ? `已取消「${item.name}」的默认设置` : `已把「${item.name}」设为组织默认模型`);
    } catch (error) {
      showApiError(error);
    }
  };
  const toggleEnabled = async (item: ModelProfile) => {
    try {
      await update.mutateAsync({ id: item.id, body: { enabled: !item.enabled } });
      feedback.success(item.enabled ? `已停用「${item.name}」，输入区不再提供` : `已启用「${item.name}」`);
    } catch (error) {
      showApiError(error);
    }
  };
  const confirmRemove = (item: ModelProfile) => {
    modal.confirm({
      title: `删除模型「${item.name}」？`,
      content: "已经用它跑过的运行不受影响；之后发起的运行不会再选用它。",
      okText: "删除",
      okButtonProps: { danger: true },
      cancelText: "取消",
      onOk: async () => {
        try {
          await remove.mutateAsync(item.id);
          feedback.success("已删除模型配置");
        } catch (error) {
          showApiError(error);
        }
      },
    });
  };

  const rowMenu = (event: ReactMouseEvent, item: ModelProfile) => {
    if (!canManage) return;
    contextMenu.open(event, [
      { key: "test", label: "测试连接", onClick: () => void runTest(blank, item) },
      divider(),
      { key: "default", label: item.is_default ? "取消默认" : "设为默认模型", onClick: () => void toggleDefault(item) },
      { key: "enabled", label: item.enabled ? "停用" : "启用", onClick: () => void toggleEnabled(item) },
      { key: "copy", label: "复制为新模型（沿用密钥）", onClick: () => openCreate(item) },
      { key: "edit", label: "编辑", onClick: () => openEdit(item) },
      divider(),
      { key: "remove", label: "删除", danger: true, onClick: () => confirmRemove(item) },
    ]);
  };

  const columns: ColumnsType<ModelProfile> = [
    {
      title: "名称",
      dataIndex: "name",
      width: 180,
      ellipsis: true,
      render: (name: string, item) => (
        <span className="model-table-name">
          <span className="truncate">{name}</span>
          {item.is_default && (
            <Tooltip title="组织默认模型：没有另行选择时使用">
              <StarFilled style={{ color: "var(--warning)", fontSize: 12, flexShrink: 0 }} aria-label="默认" />
            </Tooltip>
          )}
        </span>
      ),
    },
    {
      title: "模型",
      key: "model",
      width: 220,
      ellipsis: true,
      render: (_value: unknown, item) => (
        <span className="model-table-model">
          <span className="mono model-table-id">{item.model}</span>
          <span className="text-tertiary model-table-protocol">{item.protocol_label}</span>
        </span>
      ),
    },
    {
      title: "接口地址",
      dataIndex: "base_url",
      width: 260,
      ellipsis: true,
      render: (url: string) => <span className="mono" style={{ fontSize: 11 }}>{url}</span>,
    },
    {
      title: "密钥",
      dataIndex: "api_key_hint",
      width: 96,
      render: (hint: string | null) => <span className="mono text-tertiary">{hint ?? "-"}</span>,
    },
    {
      title: "计费倍率",
      key: "factor",
      width: 110,
      render: (_value: unknown, item: ModelProfile) =>
        item.price_factor === null ? (
          <Tooltip title="没有查到该模型的公开单价，未标注倍率">
            <span className="text-tertiary">未标注</span>
          </Tooltip>
        ) : (
          <Tooltip title={`按输入单价相对通义千问 Max（2.4 元 / 百万 token）计算，约为 ${formatFactor(item.price_factor)} 倍（标准 / 忙时公开价）`}>
            <span className="model-factor">×{formatFactor(item.price_factor)}</span>
          </Tooltip>
        ),
    },
    {
      title: "单价（元 / 百万）",
      key: "price",
      width: 150,
      render: (_value: unknown, item: ModelProfile) => {
        const input = item.effective_price_input_per_1m ?? item.price_input_per_1m;
        const output = item.effective_price_output_per_1m ?? item.price_output_per_1m;
        if (!input && !output) return <span className="text-tertiary">未配置</span>;
        return (
          <Tooltip title={`输入 ¥${input} / 百万 token，输出 ¥${output} / 百万 token；费用按此单价记入人民币`}>
            <span className="mono" style={{ fontSize: 11 }}>¥{input} / ¥{output}</span>
          </Tooltip>
        );
      },
    },
    {
      title: "连接测试",
      key: "check",
      width: 130,
      render: (_value: unknown, item) => (
        <Tooltip title={item.last_check_at ? `${formatDateTime(item.last_check_at)}：${item.last_check_message ?? ""}` : "还没有测试过"}>
          <span>
            {item.last_check_ok === null ? (
              <span className="text-tertiary">未检测</span>
            ) : (
              <Chip tone={item.last_check_ok ? "success" : "error"}>
                {item.last_check_ok ? <CheckCircleFilled /> : <CloseCircleFilled />} {item.last_check_ok ? "通过" : "失败"}
              </Chip>
            )}
          </span>
        </Tooltip>
      ),
    },
    {
      title: "状态",
      dataIndex: "enabled",
      width: 80,
      render: (enabled: boolean) => <Chip tone={enabled ? "success" : "neutral"}>{enabled ? "启用" : "停用"}</Chip>,
    },
    ...(canManage
      ? [
          {
            title: "",
            key: "actions",
            width: 196,
            render: (_value: unknown, item: ModelProfile) => (
              <span onClick={(event) => event.stopPropagation()} style={{ display: "inline-flex", gap: 2 }}>
                <Tooltip title="测试连接">
                  <Button size="small" type="text" icon={<ThunderboltOutlined />} loading={test.isPending} onClick={() => void runTest(blank, item)} aria-label="测试连接" />
                </Tooltip>
                <Tooltip title={item.is_default ? "取消默认" : "设为默认模型"}>
                  <Button size="small" type="text" icon={item.is_default ? <StarFilled style={{ color: "var(--warning)" }} /> : <StarOutlined />} onClick={() => void toggleDefault(item)} aria-label="设为默认" />
                </Tooltip>
                <Tooltip title={item.enabled ? "停用" : "启用"}>
                  <Switch size="small" checked={item.enabled} loading={update.isPending} onChange={() => void toggleEnabled(item)} aria-label="启用状态" />
                </Tooltip>
                <Tooltip title="复制为新模型">
                  <Button size="small" type="text" icon={<CopyOutlined />} onClick={() => openCreate(item)} aria-label="复制为新模型" />
                </Tooltip>
                <Tooltip title="编辑">
                  <Button size="small" type="text" icon={<EditOutlined />} onClick={() => openEdit(item)} aria-label="编辑" />
                </Tooltip>
              </span>
            ),
          },
        ]
      : []),
  ];

  const rows = models.data?.models ?? [];
  const groups = Array.from(new Set(rows.map((item) => item.group_name).filter(Boolean) as string[]));
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set());
  const grouped = useMemo(() => {
    const map = new Map<string, ModelProfile[]>();
    for (const item of rows) {
      const name = item.group_name?.trim() || "未分组";
      map.set(name, [...(map.get(name) ?? []), item]);
    }
    const priority = (name: string) => (name === "未分组" ? 9 : name.startsWith("百炼") ? 0 : name === "AITO" ? 1 : 2);
    return Array.from(map, ([name, items]) => ({ name, items }))
      .sort((a, b) => priority(a.name) - priority(b.name) || a.name.localeCompare(b.name, "zh-Hans-CN"));
  }, [rows]);
  const allCollapsed = grouped.length > 0 && grouped.every((group) => collapsed.has(group.name));
  const toggleGroup = (name: string) => setCollapsed((previous) => {
    const next = new Set(previous);
    if (next.has(name)) next.delete(name);
    else next.add(name);
    return next;
  });
  const toggleAll = () => setCollapsed(allCollapsed ? new Set() : new Set(grouped.map((group) => group.name)));
  return (
    <section className="panel anim-fade-up">
      <div className="panel-head">
        <span className="panel-head-title">模型</span>
        {grouped.length > 0 && (
          <Button size="small" type="text" onClick={toggleAll}>{allCollapsed ? "全部展开" : "全部收起"}</Button>
        )}
        {canManage && (
          <Button type="primary" icon={<PlusOutlined />} onClick={() => openCreate()}>
            添加模型
          </Button>
        )}
      </div>
      {models.isError ? (
        <div className="panel-body">
          <ErrorState title="无法加载模型配置" error={models.error} onRetry={() => void models.refetch()} />
        </div>
      ) : (
        <div className="panel-body model-groups">
          {grouped.map((group) => {
            const collapsedNow = collapsed.has(group.name);
            return (
              <section className="model-group" key={group.name}>
                <button type="button" className="model-group-head" aria-expanded={!collapsedNow} onClick={() => toggleGroup(group.name)}>
                  <RightOutlined className="model-group-caret" rotate={collapsedNow ? 0 : 90} />
                  <FolderOutlined />
                  <span className="model-group-name">{group.name}</span>
                  <span className="model-group-count">{group.items.length}</span>
                </button>
                {!collapsedNow && (
                  <Table rowKey="id" size="small" tableLayout="fixed" loading={models.isLoading} dataSource={group.items} columns={columns} scroll={{ x: 1240 }}
                    pagination={false}
                    locale={{ emptyText: "这个分组还没有模型" }} onRow={(item: ModelProfile) => ({ onContextMenu: (event) => rowMenu(event, item) })} />
                )}
              </section>
            );
          })}
          {!grouped.length && <div className="panel-body text-tertiary">还没有添加模型，当前使用平台默认配置</div>}
        </div>
      )}
      {canManage && (
        <Modal open={open} title={editing ? `编辑「${editing.name}」` : "添加模型"} okText="保存" cancelText="取消" confirmLoading={create.isPending || update.isPending}
          onOk={() => form.submit()} onCancel={() => setOpen(false)} destroyOnHidden width={560}>
          <Form<FormValues> form={form} layout="vertical" onFinish={(values) => void submit(values)}>
            <Form.Item label="常用服务商" style={{ marginBottom: 12 }}>
              <span style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                {PROVIDER_PRESETS.map((preset) => (
                  <Button key={preset.key} size="small" onClick={() => form.setFieldsValue({ protocol: preset.protocol, base_url: preset.base_url, ...(preset.group ? { group_name: preset.group } : {}) })}>
                    {preset.label}
                  </Button>
                ))}
              </span>
            </Form.Item>
            <Form.Item name="name" label="名称" rules={[{ required: true, message: "请输入名称" }, { max: 100, message: "最多 100 个字符" }]} extra="显示在输入区的模型切换里，例如「DeepSeek Flash」">
              <Input placeholder="例如：通义千问 Plus" />
            </Form.Item>
            <Form.Item name="group_name" label="分组" extra="按接口来源分组，输入区的模型切换里会作为一个可折叠的目录，例如「百炼 · 默认业务空间」「AITO」">
              <AutoComplete
                allowClear
                placeholder="例如：AITO"
                options={groups.map((group) => ({ value: group }))}
                filterOption={(input, option) => String(option?.value ?? "").toLowerCase().includes(input.toLowerCase())}
              />
            </Form.Item>
            <span style={{ display: "grid", gridTemplateColumns: "170px 1fr", gap: 12 }}>
              <Form.Item name="protocol" label="协议" rules={[{ required: true, message: "请选择协议" }]}>
                <Select options={PROTOCOL_OPTIONS} aria-label="协议" />
              </Form.Item>
              <Form.Item name="base_url" label="接口地址" rules={[{ required: true, message: "请输入接口地址" }]} extra="Anthropic 兼容填到 /anthropic，OpenAI 兼容填到 /v1">
                <Input placeholder="https://api.example.com/v1" />
              </Form.Item>
            </span>
            <Form.Item name="model" label="模型 ID" rules={[{ required: true, message: "请输入模型 ID" }, { max: 200, message: "最多 200 个字符" }]} extra="请求里发给接口的名称，以服务商控制台为准">
              <Input placeholder="例如：deepseek-chat" />
            </Form.Item>
            {editing ? (
              <Form.Item name="api_key" label="更换 API 密钥" extra="留空保持原密钥不变；密钥加密保存，保存后不再回显">
                <Input.Password autoComplete="new-password" placeholder={`当前 ${editing.api_key_hint ?? "-"}`} />
              </Form.Item>
            ) : (
              <>
                <Form.Item name="api_key" label="API 密钥" extra="加密保存，保存后不再回显">
                  <Input.Password autoComplete="new-password" placeholder="sk-…" />
                </Form.Item>
                <Form.Item name="inherit_key_from" label="或沿用已有模型的密钥" extra="同一服务商添加多个模型时，可以直接复用已保存的密钥">
                  <Select allowClear placeholder="不沿用" aria-label="沿用密钥" popupMatchSelectWidth={false}
                    options={rows.map((item) => ({ value: item.id, label: `${item.name}（${item.api_key_hint ?? "-"}）` }))}
                    onChange={(value) => value && form.setFieldValue("api_key", undefined)} />
                </Form.Item>
              </>
            )}
            <span style={{ display: "grid", gridTemplateColumns: "1fr 1fr auto", gap: 12, alignItems: "end" }}>
              <Form.Item name="price_input_per_1m" label="输入单价（元 / 百万 token）">
                <InputNumber min={0} step={0.1} style={{ width: "100%" }} aria-label="输入单价" />
              </Form.Item>
              <Form.Item name="price_output_per_1m" label="输出单价（元 / 百万 token）">
                <InputNumber min={0} step={0.1} style={{ width: "100%" }} aria-label="输出单价" />
              </Form.Item>
              <Form.Item name="is_default" label="设为默认" valuePropName="checked">
                <Switch aria-label="设为默认" />
              </Form.Item>
            </span>
            <Button icon={<ThunderboltOutlined />} loading={test.isPending} onClick={() => void form.validateFields(["protocol", "base_url", "model"]).then((values) => runTest({ ...form.getFieldsValue(), ...values }))}>
              保存前先测试连接
            </Button>
          </Form>
        </Modal>
      )}
      {contextMenu.element}
    </section>
  );
}
