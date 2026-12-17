import { useState, type MouseEvent as ReactMouseEvent } from "react";
import { App, Button, Form, Input, Modal, Select, Table } from "antd";
import type { ColumnsType } from "antd/es/table";
import { ReloadOutlined, UserAddOutlined } from "@ant-design/icons";
import { showApiError } from "../api/client";
import {
  useAddMember,
  useAdminStatus,
  useMembers,
  useReadyz,
  useRemoveMember,
  useSetUserActive,
  useUpdateMemberRole,
  useWorkspaces,
  type AddMemberBody,
} from "../api/queries";
import type { Member } from "../api/types";
import { divider, useContextMenu } from "../components/ContextMenu";
import { ErrorState, PageHeader } from "../components/States";
import { Chip } from "../components/Tone";
import { ModelsCard } from "../components/ModelsCard";
import { useCan } from "../lib/can";
import { copyText } from "../lib/clipboard";
import { feedback } from "../lib/feedback";
import { ROLE_LABEL } from "../lib/labels";

export function AdminPage() {
  const can = useCan();
  if (!can("admin", "read")) return <div className="page-body"><ErrorState title="没有管理权限" error={new Error("当前角色看不到管理页面")} /></div>;
  return (
    <div className="page-body is-narrow">
      <div className="page-stack">
        <PageHeader title="成员管理" description="查看系统运行状态，管理模型配置、成员账号与角色。" />
        <SystemStatusCard />
        <ModelsCard />
        <MembersCard />
      </div>
    </div>
  );
}

function SystemStatusCard() {
  const status = useAdminStatus(true);
  const readyz = useReadyz(true);
  const checks = Object.entries(readyz.data?.checks ?? {}).map(([name, value]) => ({ key: name, name, status: value }));

  if (status.isError) return <ErrorState title="无法加载系统状态" error={status.error} onRetry={() => void status.refetch()} />;
  return (
    <section className="panel anim-fade-up">
      <div className="panel-head">
        <span className="panel-head-title">系统状态</span>
        <Chip tone={readyz.data ? (readyz.data.ok ? "success" : "error") : "neutral"}>{readyz.data ? (readyz.data.ok ? "服务正常" : "服务异常") : "检查中"}</Chip>
        <Button size="small" type="text" icon={<ReloadOutlined />} loading={readyz.isFetching || status.isFetching} onClick={() => { void status.refetch(); void readyz.refetch(); }} aria-label="刷新" />
      </div>
      <div className="panel-body">
        <div className="stat-grid" style={{ gridTemplateColumns: "repeat(2, minmax(0, 1fr))", gap: 12 }}>
          {[
            { label: "活跃运行", value: status.data?.active_runs ?? 0 },
            { label: "运行环境", value: status.data?.sandbox === "docker" ? "容器隔离" : "本机" },
          ].map((item) => (
            <div key={item.label} className="stat-card" style={{ padding: "12px 16px" }}>
              <div className="stat-card-label">{item.label}</div>
              <div className="stat-card-value">{item.value}</div>
            </div>
          ))}
        </div>
        <div className="section-title" style={{ marginTop: 14 }}>服务检查</div>
        {readyz.isError ? (
          <ErrorState compact title="服务检查请求失败" error={readyz.error} onRetry={() => void readyz.refetch()} />
        ) : (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(180px, 1fr))", gap: 6 }}>
            {checks.map((check) => (
              <div key={check.key} className="row-item" style={{ animation: "none", padding: "4px 8px", cursor: "default" }}>
                <span className="status-dot" style={{ background: check.status === "ok" ? "var(--success)" : "var(--error)" }} />
                <div className="row-item-main">
                  <div className="row-item-title" style={{ fontSize: 12.5 }}>{CHECK_LABEL[check.name] ?? check.name}</div>
                </div>
                <span className="text-tertiary" style={{ fontSize: 12 }}>{check.status === "ok" ? "正常" : "异常"}</span>
              </div>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}

const CHECK_LABEL: Record<string, string> = { database: "数据库", queue: "任务队列", object_store: "文件存储", storage: "文件存储", mcp: "MCP 网关" };

const ROLE_TONE: Record<string, "warning" | "error" | "accent" | "neutral"> = { admin: "warning", approver: "error", member: "accent", viewer: "neutral" };

function MembersCard() {
  const can = useCan();
  const canManage = can("members", "manage");
  const members = useMembers(can("members", "read"));
  const workspaces = useWorkspaces();
  const addMember = useAddMember();
  const updateRole = useUpdateMemberRole();
  const removeMember = useRemoveMember();
  const setUserActive = useSetUserActive();
  const { modal } = App.useApp();
  const contextMenu = useContextMenu();
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<Member | null>(null);
  const [form] = Form.useForm<AddMemberBody>();
  const [editForm] = Form.useForm<{ display_name: string; role: string }>();
  const [keyword, setKeyword] = useState("");

  if (!can("members", "read")) return null;

  const changeRole = async (member: Member, role: string) => {
    try {
      await updateRole.mutateAsync({ userId: member.user_id, body: { role, workspace_id: member.workspace_id } });
      feedback.success(`已把 ${member.display_name || member.email} 的角色改为${ROLE_LABEL[role] ?? role}`);
    } catch (error) {
      showApiError(error);
    }
  };

  const confirmRemove = (member: Member) => {
    modal.confirm({
      title: `移除成员 ${member.email}？`,
      content: "账号本身保留，只是失去本组织的访问权。",
      okText: "移除",
      okButtonProps: { danger: true },
      cancelText: "取消",
      onOk: async () => {
        try {
          await removeMember.mutateAsync({ userId: member.user_id, workspaceId: member.workspace_id });
          feedback.success("已移除成员");
        } catch (error) {
          showApiError(error);
        }
      },
    });
  };

  const toggleActive = async (member: Member) => {
    try {
      await setUserActive.mutateAsync({ userId: member.user_id, isActive: !member.is_active });
      feedback.success(member.is_active ? `已停用 ${member.email}，其现有登录立即失效` : `已启用 ${member.email}`);
    } catch (error) {
      showApiError(error);
    }
  };

  const openEdit = (member: Member) => {
    editForm.setFieldsValue({ display_name: member.display_name || member.email.split("@")[0], role: member.role });
    setEditing(member);
  };

  const submitEdit = async (values: { display_name: string; role: string }) => {
    if (!editing) return;
    try {
      await updateRole.mutateAsync({
        userId: editing.user_id,
        body: { role: values.role, display_name: values.display_name, workspace_id: editing.workspace_id },
      });
      feedback.success("成员信息已更新");
      setEditing(null);
    } catch (error) {
      showApiError(error);
    }
  };

  const submit = async (values: AddMemberBody) => {
    try {
      const result = await addMember.mutateAsync({ ...values, workspace_id: values.workspace_id ?? null });
      feedback.success(result.member.created ? "已创建账号并加入组织" : "已加入组织");
      setOpen(false);
      form.resetFields();
    } catch (error) {
      showApiError(error);
    }
  };

  const onRowMenu = (event: ReactMouseEvent, member: Member) => {
    contextMenu.open(event, [
      { key: "copy", label: "复制邮箱", onClick: () => void copyText(member.email).then((ok) => (ok ? feedback.success("已复制") : feedback.error("复制失败"))) },
      ...(canManage && member.is_active
        ? [
            divider(),
            { key: "edit", label: "编辑成员", onClick: () => openEdit(member) },
            divider(),
            ...(members.data?.roles ?? []).map((role) => ({
              key: `role:${role}`,
              label: `设为${ROLE_LABEL[role] ?? role}`,
              disabled: role === member.role,
              onClick: () => void changeRole(member, role),
            })),
            divider(),
            { key: "toggle", label: member.is_active ? "停用账号" : "启用账号", onClick: () => void toggleActive(member) },
            { key: "remove", label: "移除成员", danger: true, onClick: () => confirmRemove(member) },
          ]
        : []),
    ]);
  };

  const rows = (members.data?.members ?? []).filter((member) => !keyword.trim() || `${member.email} ${member.display_name} ${member.workspace_name ?? ""}`.toLowerCase().includes(keyword.trim().toLowerCase()));

  const columns: ColumnsType<Member> = [
    {
      title: "成员",
      render: (_value: unknown, member) => (
        <span>
          <div style={{ fontWeight: 500 }}>{member.display_name || member.email}</div>
          <div className="mono" style={{ color: "var(--text-3)", fontSize: 11 }}>{member.email}</div>
        </span>
      ),
    },
    {
      title: "角色",
      dataIndex: "role",
      width: 170,
      render: (role: string, member) =>
        canManage && member.is_active ? (
          <Select size="small" value={role} style={{ width: 120 }} options={(members.data?.roles ?? []).map((item) => ({ value: item, label: ROLE_LABEL[item] ?? item }))} onChange={(value) => void changeRole(member, value)} aria-label="角色" />
        ) : (
          <Chip tone={ROLE_TONE[role] ?? "neutral"}>{ROLE_LABEL[role] ?? role}</Chip>
        ),
    },
    {
      title: "工作区",
      key: "workspace",
      width: 180,
      render: (_value: unknown, member) => member.workspace_name ?? (member.workspace_id ? "限定工作区" : "全部工作区"),
    },
    {
      title: "状态",
      dataIndex: "is_active",
      width: 90,
      render: (active: boolean) => <Chip tone={active ? "success" : "neutral"}>{active ? "启用" : "停用"}</Chip>,
    },
    ...(canManage
      ? [
          {
            title: "操作",
            key: "actions",
            width: 190,
            render: (_value: unknown, member: Member) => (
              <span onClick={(event) => event.stopPropagation()} style={{ display: "inline-flex", gap: 2 }}>
                <Button size="small" type="text" onClick={() => openEdit(member)}>编辑</Button>
                <Button size="small" type="text" loading={setUserActive.isPending} onClick={() => void toggleActive(member)}>
                  {member.is_active ? "停用" : "启用"}
                </Button>
                <Button size="small" type="text" danger loading={removeMember.isPending} onClick={() => confirmRemove(member)}>
                  移除
                </Button>
              </span>
            ),
          },
        ]
      : []),
  ];

  return (
    <section className="panel anim-fade-up">
      <div className="panel-head">
        <span className="panel-head-title">成员</span>
        <Input.Search allowClear size="small" placeholder="搜索成员" value={keyword} onChange={(event) => setKeyword(event.target.value)} style={{ width: 220 }} />
        {canManage && (
          <Button type="primary" icon={<UserAddOutlined />} onClick={() => setOpen(true)}>
            添加成员
          </Button>
        )}
      </div>
      {members.isError ? (
        <div className="panel-body">
          <ErrorState title="无法加载成员" error={members.error} onRetry={() => void members.refetch()} />
        </div>
      ) : (
        <Table rowKey={(member) => `${member.user_id}-${member.workspace_id ?? ""}`} size="small" loading={members.isLoading} dataSource={rows} columns={columns} scroll={{ x: 640 }} pagination={rows.length > 20 ? { pageSize: 20, size: "small" } : false} locale={{ emptyText: "没有匹配的成员" }} onRow={(member: Member) => ({ onContextMenu: (event) => onRowMenu(event, member) })} />
      )}
      <Modal open={open} title="添加成员" okText="添加" cancelText="取消" confirmLoading={addMember.isPending} onOk={() => form.submit()} onCancel={() => setOpen(false)} destroyOnHidden>
        <Form<AddMemberBody> form={form} layout="vertical" initialValues={{ role: "member" }} onFinish={(values) => void submit(values)}>
          <Form.Item name="email" label="邮箱" rules={[{ required: true, message: "请输入邮箱" }, { type: "email", message: "邮箱格式不正确" }]}>
            <Input placeholder="name@company.com" />
          </Form.Item>
          <Form.Item name="display_name" label="显示名" extra="账号不存在时用于创建新账号，留空则取邮箱前缀">
            <Input />
          </Form.Item>
          <Form.Item name="role" label="角色" rules={[{ required: true, message: "请选择角色" }]}>
            <Select options={(members.data?.roles ?? []).map((role) => ({ value: role, label: ROLE_LABEL[role] ?? role }))} />
          </Form.Item>
          <Form.Item name="workspace_id" label="限定工作区" extra="不选则可以访问组织的全部工作区">
            <Select allowClear placeholder="不限定" options={(workspaces.data?.workspaces ?? []).map((workspace) => ({ value: workspace.id, label: workspace.name }))} />
          </Form.Item>
          <Form.Item name="password" label="初始密码" extra="账号已存在时忽略" rules={[{ required: true, message: "请输入初始密码" }]}>
            <Input.Password autoComplete="new-password" />
          </Form.Item>
        </Form>
      </Modal>
      <Modal open={!!editing} title="编辑成员" okText="保存" cancelText="取消" confirmLoading={updateRole.isPending} onOk={() => editForm.submit()} onCancel={() => setEditing(null)} destroyOnHidden>
        <Form<{ display_name: string; role: string }> form={editForm} layout="vertical" onFinish={(values) => void submitEdit(values)}>
          <Form.Item label="账号">
            <Input value={editing?.email} disabled />
          </Form.Item>
          <Form.Item name="display_name" label="显示名" rules={[{ required: true, message: "请输入显示名" }]}>
            <Input maxLength={80} />
          </Form.Item>
          <Form.Item name="role" label="角色" rules={[{ required: true, message: "请选择角色" }]}>
            <Select options={(members.data?.roles ?? []).map((role) => ({ value: role, label: ROLE_LABEL[role] ?? role }))} />
          </Form.Item>
        </Form>
      </Modal>
      {contextMenu.element}
    </section>
  );
}
