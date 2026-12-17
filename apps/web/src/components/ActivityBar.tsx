import { useState, type MouseEvent as ReactMouseEvent, type ReactNode } from "react";
import { Dropdown, Tooltip } from "antd";
import {
  ApartmentOutlined,
  BarChartOutlined,
  BookOutlined,
  ClockCircleOutlined,
  CodeSandboxOutlined,
  ControlOutlined,
  DatabaseOutlined,
  DownOutlined,
  ExperimentOutlined,
  FileSearchOutlined,
  FileTextOutlined,
  HomeOutlined,
  InboxOutlined,
  LogoutOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  MessageOutlined,
  MoonOutlined,
  RightOutlined,
  SafetyCertificateOutlined,
  SettingOutlined,
  SunOutlined,
  SwapOutlined,
  ThunderboltOutlined,
  ToolOutlined,
  VerticalLeftOutlined,
  VerticalRightOutlined,
} from "@ant-design/icons";
import { useLocation, useNavigate } from "react-router-dom";
import { showApiError } from "../api/client";
import { usePendingApprovalCount } from "../api/queries";
import { canSeeModule, useCan } from "../lib/can";
import { ROLE_LABEL } from "../lib/labels";
import { useAuthStore } from "../stores/auth";
import { useUiStore } from "../stores/ui";
import { BrandMark } from "./BrandMark";

type NavItem = {
  key: string;
  icon: ReactNode;
  label: string;
  perm: readonly [string, string];
};

/** 左侧导航按使用频率归类，避免十几个治理入口平铺；分组可折叠 */
const NAV_GROUPS: { id: string; label: string; items: NavItem[] }[] = [
  {
    id: "work",
    label: "常用",
    items: [
      { key: "/console", icon: <HomeOutlined />, label: "首页", perm: ["sessions", "read"] },
      { key: "/chat", icon: <MessageOutlined />, label: "对话", perm: ["sessions", "create"] },
      { key: "/inbox", icon: <InboxOutlined />, label: "待我审批", perm: ["approvals", "read"] },
      { key: "/automations", icon: <ClockCircleOutlined />, label: "定时任务", perm: ["automations", "read"] },
      { key: "/usage", icon: <BarChartOutlined />, label: "用量统计", perm: ["runs", "read"] },
    ],
  },
  {
    id: "safety",
    label: "安全与权限",
    items: [
      { key: "/hooks", icon: <ThunderboltOutlined />, label: "事件规则", perm: ["blueprint", "read"] },
      { key: "/policy", icon: <SafetyCertificateOutlined />, label: "权限管理", perm: ["blueprint", "read"] },
      { key: "/sandbox", icon: <CodeSandboxOutlined />, label: "沙箱环境", perm: ["blueprint", "read"] },
      { key: "/tools", icon: <ToolOutlined />, label: "工具与 MCP", perm: ["blueprint", "read"] },
    ],
  },
  {
    id: "cognition",
    label: "内容管理",
    items: [
      { key: "/skills", icon: <BookOutlined />, label: "技能库", perm: ["blueprint", "read"] },
      { key: "/memory", icon: <DatabaseOutlined />, label: "记忆库", perm: ["blueprint", "read"] },
      { key: "/context", icon: <FileTextOutlined />, label: "上下文配置", perm: ["blueprint", "read"] },
      { key: "/swarm", icon: <ApartmentOutlined />, label: "多代理协作", perm: ["blueprint", "read"] },
    ],
  },
  {
    id: "quality",
    label: "系统管理",
    items: [
      { key: "/eval", icon: <ExperimentOutlined />, label: "运行分析", perm: ["blueprint", "read"] },
      { key: "/config", icon: <ControlOutlined />, label: "系统配置", perm: ["blueprint", "read"] },
      { key: "/audit", icon: <FileSearchOutlined />, label: "操作日志", perm: ["audit", "read"] },
      { key: "/admin", icon: <SettingOutlined />, label: "成员管理", perm: ["admin", "read"] },
    ],
  },
];

/** 最左侧的导航栏：默认只显示图标，可以展开成带文字的菜单；会话列表的开关也在这一栏。 */
export function ActivityBar({ narrow, onResizeStart }: { narrow: boolean; onResizeStart?: (event: ReactMouseEvent) => void }) {
  const navigate = useNavigate();
  const location = useLocation();
  const can = useCan();
  const user = useAuthStore((state) => state.user);
  const logout = useAuthStore((state) => state.logout);
  const switchTenant = useAuthStore((state) => state.switchTenant);
  const resolvedTheme = useUiStore((state) => state.resolvedTheme);
  const toggleTheme = useUiStore((state) => state.toggleTheme);
  const sidebarCollapsed = useUiStore((state) => state.sidebarCollapsed);
  const setSidebarCollapsed = useUiStore((state) => state.setSidebarCollapsed);
  const navExpanded = useUiStore((state) => state.navExpanded);
  const setNavExpanded = useUiStore((state) => state.setNavExpanded);
  const pending = usePendingApprovalCount(can("approvals", "read"));
  const [closedGroups, setClosedGroups] = useState<Record<string, boolean>>({});

  const section = `/${location.pathname.split("/")[1] || "console"}`;
  const pendingCount = pending.data?.total ?? 0;
  const tenants = user ? Array.from(new Map(user.memberships.map((m) => [m.tenant_id, m])).values()) : [];

  const groups = NAV_GROUPS.map((group) => ({
    ...group,
    items: group.items.filter((item) => canSeeModule(user?.role, item.key) && can(item.perm[0], item.perm[1])),
  })).filter((group) => group.items.length > 0);

  const toggleGroup = (id: string) => setClosedGroups((current) => ({ ...current, [id]: !current[id] }));

  const renderItem = (item: NavItem) => {
    const badge = item.key === "/inbox" && pendingCount > 0 ? (pendingCount > 99 ? "99+" : String(pendingCount)) : null;
    return (
      <Tooltip key={item.key} title={navExpanded ? "" : item.label} placement="right">
        <button
          type="button"
          className={`activity-button ${section === item.key ? "is-active" : ""}`}
          aria-label={item.label}
          aria-current={section === item.key ? "page" : undefined}
          onClick={() => navigate(item.key)}
        >
          {item.icon}
          {navExpanded && <span className="activity-label">{item.label}</span>}
          {badge && <span className="activity-badge">{badge}</span>}
        </button>
      </Tooltip>
    );
  };

  const navItems = groups.map((group, index) => {
    const closed = navExpanded && !!closedGroups[group.id];
    const containsActive = group.items.some((item) => item.key === section);
    return (
      <div key={group.id} className="activity-group">
        {navExpanded ? (
          <button
            type="button"
            className={`activity-group-title ${containsActive ? "is-active-group" : ""}`}
            aria-expanded={!closed}
            onClick={() => toggleGroup(group.id)}
          >
            <span>{group.label}</span>
            {closed ? <RightOutlined /> : <DownOutlined />}
          </button>
        ) : (
          index > 0 && <span className="activity-group-sep" aria-hidden="true" />
        )}
        {!closed && group.items.map(renderItem)}
      </div>
    );
  });

  const tools = [
    { key: "theme", label: resolvedTheme === "dark" ? "切换到浅色" : "切换到深色", icon: resolvedTheme === "dark" ? <SunOutlined /> : <MoonOutlined />, onClick: toggleTheme },
    ...(!narrow
      ? [{
          key: "sidebar",
          label: sidebarCollapsed ? "展开会话列表" : "收起会话列表",
          icon: sidebarCollapsed ? <VerticalRightOutlined /> : <VerticalLeftOutlined />,
          onClick: () => setSidebarCollapsed(!sidebarCollapsed),
        }]
      : []),
  ];

  const userMenu = {
    items: [
      { key: "who", label: <div className="activity-user-line"><strong>{user?.display_name || user?.email}</strong><span>{ROLE_LABEL[user?.role ?? ""] ?? user?.role}</span></div>, disabled: true },
      ...(tenants.length > 1
        ? [
            { type: "divider" as const },
            ...tenants.map((tenant) => ({
              key: `tenant:${tenant.tenant_id}`,
              icon: <SwapOutlined />,
              label: `${tenant.tenant_name}${tenant.tenant_id === user?.tenant_id ? "（当前）" : ""}`,
            })),
          ]
        : []),
      { type: "divider" as const },
      { key: "logout", icon: <LogoutOutlined />, label: "退出登录", danger: true },
    ],
    onClick: async ({ key }: { key: string }) => {
      if (key === "logout") {
        try {
          await logout();
          navigate("/login");
        } catch (error) {
          showApiError(error);
        }
        return;
      }
      if (key.startsWith("tenant:")) {
        try {
          await switchTenant(key.slice("tenant:".length));
          navigate("/console");
        } catch (error) {
          showApiError(error);
        }
      }
    },
  };

  return (
    <aside className={`activity-bar ${navExpanded ? "is-expanded" : ""}`} aria-label="主导航">
      <div className="activity-top">
        <div className="activity-logo brand-gradient brand-logo" title="Triad">
          <BrandMark size={26} />
        </div>
        {navExpanded && <span className="activity-brand">Triad</span>}
        <Tooltip title={navExpanded ? "收起菜单" : "展开菜单"} placement="right">
          <button
            type="button"
            className="activity-button"
            aria-label={navExpanded ? "收起菜单" : "展开菜单"}
            aria-expanded={navExpanded}
            onClick={() => setNavExpanded(!navExpanded)}
          >
            {navExpanded ? <MenuFoldOutlined /> : <MenuUnfoldOutlined />}
          </button>
        </Tooltip>
      </div>
      <nav className="activity-nav">{navItems}</nav>
      <div className="activity-tools">
        {tools.map((tool) => (
          <Tooltip key={tool.key} title={navExpanded ? "" : tool.label} placement="right">
            <button type="button" className="activity-button" aria-label={tool.label} onClick={tool.onClick}>
              {tool.icon}
              {navExpanded && <span className="activity-label">{tool.label}</span>}
            </button>
          </Tooltip>
        ))}
        <Dropdown menu={userMenu} placement={navExpanded ? "topLeft" : "topRight"} trigger={["click"]}>
          <button type="button" className={navExpanded ? "activity-user" : "activity-avatar"} aria-label="账号菜单">
            <span className="activity-avatar">{(user?.display_name || user?.email || "?").slice(0, 1).toUpperCase()}</span>
            {navExpanded && (
              <span className="activity-user-text">
                <strong>{user?.display_name || user?.email}</strong>
                <span>{ROLE_LABEL[user?.role ?? ""] ?? user?.role}</span>
              </span>
            )}
          </button>
        </Dropdown>
      </div>
      {navExpanded && onResizeStart && (
        <div
          className="resize-handle"
          role="separator"
          aria-orientation="vertical"
          aria-label="拖动调整菜单宽度"
          onMouseDown={onResizeStart}
        />
      )}
    </aside>
  );
}
