import { useEffect, useMemo, useRef, useState, type MouseEvent as ReactMouseEvent } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { Button, Checkbox, Input, Segmented, Select, Tooltip } from "antd";
import {
  CheckCircleFilled,
  CheckSquareOutlined,
  ClockCircleOutlined,
  CloseOutlined,
  CopyOutlined,
  DeleteOutlined,
  EditOutlined,
  ExclamationCircleFilled,
  FileAddOutlined,
  InboxOutlined,
  LoadingOutlined,
  MessageOutlined,
  MinusCircleOutlined,
  MoreOutlined,
  PauseCircleOutlined,
  PlusOutlined,
  PushpinOutlined,
  PushpinFilled,
  ReadOutlined,
  SearchOutlined,
  UndoOutlined,
} from "@ant-design/icons";
import { useMembers, useSessions, useWorkspaces } from "../api/queries";
import type { Scope, Session } from "../api/types";
import { useDebouncedValue } from "../hooks/useDebouncedValue";
import { useSessionActions } from "../hooks/useSessionActions";
import { SESSION_GROUP_LABEL, SESSION_GROUP_ORDER, relativeTime, sessionGroup, type SessionGroup } from "../lib/format";
import { useAuthStore } from "../stores/auth";
import { useUiStore } from "../stores/ui";
import { divider, useContextMenu, type MenuEntry } from "./ContextMenu";
import { WorkspaceContextModal } from "./WorkspaceContextModal";

type KindFilter = "all" | "chat" | "task";
type View = "active" | "archived";

function SessionStatus({ status }: { status: string | null | undefined }) {
  if (!status) return null;
  if (status === "running" || status === "queued") {
    return <LoadingOutlined className="session-status is-live" spin aria-label={status === "queued" ? "排队中" : "执行中"} title={status === "queued" ? "排队中" : "执行中"} />;
  }
  if (status === "waiting_approval") {
    return <ClockCircleOutlined className="session-status is-warning" aria-label="等待确认" title="等待确认" />;
  }
  if (status === "paused") {
    return <PauseCircleOutlined className="session-status is-warning" aria-label="已暂停" title="已暂停" />;
  }
  if (status === "needs_fix") {
    return <ExclamationCircleFilled className="session-status is-warning" aria-label="需修复" title="需修复" />;
  }
  if (status === "error" || status === "rejected") {
    return <ExclamationCircleFilled className="session-status is-error" aria-label="执行失败" title="执行失败" />;
  }
  if (status === "done") {
    return <CheckCircleFilled className="session-status is-success" aria-label="已完成" title="已完成" />;
  }
  return <MinusCircleOutlined className="session-status is-muted" aria-label="已取消" title={status === "expired" ? "已过期" : "已取消"} />;
}

function groupSessions(sessions: Session[]) {
  const groups = new Map<SessionGroup, Session[]>();
  for (const session of sessions) {
    const key = sessionGroup(session);
    groups.set(key, [...(groups.get(key) ?? []), session]);
  }
  return SESSION_GROUP_ORDER.filter((key) => groups.has(key)).map((key) => ({ key, label: SESSION_GROUP_LABEL[key], sessions: groups.get(key) ?? [] }));
}

/** 会话侧栏：默认只列当前账号自己的会话；可以多选批量整理；已归档的会话有单独的入口。 */
export function SessionSidebar({ onResizeStart }: { onResizeStart?: (event: ReactMouseEvent) => void }) {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const activeId = searchParams.get("session");
  const openSession = useUiStore((state) => state.openSession);
  const userId = useAuthStore((state) => state.user?.user_id);
  const isAdmin = useAuthStore((state) => state.user?.role === "admin");
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search, 200);
  const [kind, setKind] = useState<KindFilter>("all");
  const [workspaceId, setWorkspaceId] = useState<string | null>(null);
  const [scope, setScope] = useState<Scope>("me");
  const [view, setView] = useState<View>("active");
  const [selectMode, setSelectMode] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(() => new Set());
  const [renaming, setRenaming] = useState<Session | null>(null);
  const [contextTarget, setContextTarget] = useState<string | null>(null);
  const anchor = useRef<string | null>(null);

  const archivedView = view === "archived";
  const sessionsQuery = useSessions({
    kind: kind === "all" ? null : kind,
    workspaceId,
    search: debouncedSearch,
    archived: archivedView ? "true" : "false",
    scope,
    limit: 200,
  });
  const archivedCount = useSessions({ archived: "true", scope, limit: 1 });
  const workspaces = useWorkspaces();
  // 管理员看「全部成员」时，会话旁边标出是谁的
  const members = useMembers(isAdmin && scope === "all");
  const actions = useSessionActions();
  const contextMenu = useContextMenu();
  const workspaceList = workspaces.data?.workspaces ?? [];
  const sessions = sessionsQuery.data?.sessions ?? [];
  const groups = useMemo(() => groupSessions(sessions), [sessions]);
  const ownerNames = useMemo(() => new Map((members.data?.members ?? []).map((member) => [member.user_id, member.display_name || member.email.split("@")[0]])), [members.data]);

  const exitSelect = () => {
    setSelected(new Set());
    setSelectMode(false);
  };
  useEffect(() => {
    if (!selectMode) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        exitSelect();
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [selectMode]);

  const orderedIds = () => groups.flatMap((group) => group.sessions.map((session) => session.id));
  const toggleSelect = (session: Session, range = false) => {
    setSelectMode(true);
    setSelected((previous) => {
      const next = new Set(previous);
      if (range && anchor.current) {
        // Shift + 点击：选中从上次点的那一项到这一项
        const ids = orderedIds();
        const from = ids.indexOf(anchor.current);
        const to = ids.indexOf(session.id);
        const on = !previous.has(session.id);
        for (const id of ids.slice(Math.min(from, to), Math.max(from, to) + 1)) {
          if (on) next.add(id);
          else next.delete(id);
        }
      } else if (next.has(session.id)) {
        next.delete(session.id);
      } else {
        next.add(session.id);
      }
      return next;
    });
    anchor.current = session.id;
  };
  const allChecked = sessions.length > 0 && sessions.every((session) => selected.has(session.id));
  const toggleAll = () => setSelected(allChecked ? new Set() : new Set(orderedIds()));
  const selectedSessions = () => sessions.filter((session) => selected.has(session.id));
  // 删除前先退出多选：确认框关闭后会话已经不在列表里了
  const removeSelected = () => {
    const targets = selectedSessions();
    exitSelect();
    void actions.bulkRemove(targets);
  };

  const open = (session: Session) => {
    exitSelect();
    openSession({ sessionId: session.id, title: session.title, kind: session.kind });
    navigate(`/chat?session=${session.id}`);
  };
  const switchView = (next: View) => {
    exitSelect();
    setView(next);
  };

  const onContextMenu = (event: ReactMouseEvent, session: Session) => {
    const targets = selected.has(session.id) ? selectedSessions() : [session];
    const bulk = targets.length > 1;
    const allArchived = targets.every((item) => item.archived_at);
    const anyArchived = targets.some((item) => item.archived_at);
    const entries: Array<MenuEntry | { key: string }> = [
      { key: "open", label: "打开", onClick: () => open(session) },
      { key: "copy", label: "复制会话 ID", icon: <CopyOutlined />, onClick: () => actions.copyId(session) },
      divider(),
      { key: "rename", label: "重命名", icon: <EditOutlined />, shortcut: "F2", disabled: bulk || anyArchived, onClick: () => setRenaming(session) },
      { key: "pin", label: targets.every((item) => item.pinned_at) ? "取消置顶" : "置顶", icon: <PushpinOutlined />, disabled: anyArchived, onClick: () => targets.forEach((item) => actions.togglePin(item)) },
      {
        key: "archive",
        label: allArchived ? "取消归档" : "归档",
        icon: allArchived ? <UndoOutlined /> : <InboxOutlined />,
        onClick: () => (allArchived ? actions.bulkUnarchive(targets) : actions.bulkArchive(targets)),
      },
      divider(),
      { key: "delete", label: bulk ? `删除 ${targets.length} 个会话` : "删除", icon: <DeleteOutlined />, danger: true, shortcut: "Del", onClick: () => actions.bulkRemove(targets) },
    ];
    contextMenu.open(event, entries);
  };

  const commitRename = (title: string) => {
    if (renaming && title.trim() && title.trim() !== renaming.title) void actions.rename(renaming, title.trim());
    setRenaming(null);
  };

  const focusSibling = (element: HTMLElement, offset: number) => {
    const items = Array.from(element.parentElement?.querySelectorAll<HTMLElement>(".session-item") ?? []);
    const next = items[items.indexOf(element) + offset];
    next?.focus();
  };

  return (
    <aside className={`sidebar ${selectMode ? "is-selecting" : ""}`} aria-label="会话列表">
      {selectMode ? (
        <div className="bulk-bar">
          <Checkbox checked={allChecked} indeterminate={selected.size > 0 && !allChecked} onChange={toggleAll} aria-label="全选当前列表" />
          <span className="bulk-bar-text">{selected.size > 0 ? `已选 ${selected.size} 项` : "点选会话，Shift 可连选"}</span>
          {archivedView ? (
            <Button disabled={selected.size === 0} onClick={() => { const targets = selectedSessions(); exitSelect(); void actions.bulkUnarchive(targets); }}>
              恢复
            </Button>
          ) : (
            <Button disabled={selected.size === 0} onClick={() => { const targets = selectedSessions(); exitSelect(); void actions.bulkArchive(targets); }}>
              归档
            </Button>
          )}
          <Button danger disabled={selected.size === 0} onClick={removeSelected}>
            删除
          </Button>
          <Tooltip title="退出多选（Esc）">
            <Button type="text" icon={<CloseOutlined />} onClick={exitSelect} aria-label="退出多选" />
          </Tooltip>
        </div>
      ) : (
        <div className="sidebar-head">
          <div className="sidebar-tools">
            <Button type="primary" className="new-session-button" icon={<PlusOutlined />} onClick={() => navigate("/chat")}>
              新对话
            </Button>
            <Tooltip title="新建任务会话">
              <Button className="new-session-button" icon={<FileAddOutlined />} onClick={() => navigate("/chat?kind=task")} aria-label="新建任务会话" />
            </Tooltip>
          </div>
          <div className="sidebar-search">
            <Input
              allowClear
              prefix={<SearchOutlined style={{ color: "var(--text-3)" }} />}
              placeholder="搜索会话"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              aria-label="搜索会话"
            />
            <Tooltip title="多选，批量归档或删除">
              <Button icon={<CheckSquareOutlined />} onClick={() => setSelectMode(true)} aria-label="多选" />
            </Tooltip>
          </div>
          <div className="sidebar-filters">
            <Segmented
              value={kind}
              onChange={(value) => {
                exitSelect();
                setKind(value as KindFilter);
              }}
              options={[
                { value: "all", label: "全部" },
                { value: "chat", label: "对话" },
                { value: "task", label: "任务" },
              ]}
              aria-label="会话类型"
            />
            {isAdmin && (
              <Segmented
                value={scope}
                onChange={(value) => {
                  exitSelect();
                  setScope(value as Scope);
                }}
                options={[
                  { value: "me", label: "我的" },
                  { value: "all", label: "全部成员" },
                ]}
                aria-label="查看范围"
              />
            )}
          </div>
          {workspaceList.length > 1 && (
            <Select
              className="sidebar-workspace"
              value={workspaceId ?? workspaceList[0]?.id}
              onChange={setWorkspaceId}
              options={workspaceList.map((workspace) => ({ value: workspace.id, label: workspace.name }))}
              aria-label="工作区"
              popupMatchSelectWidth={false}
            />
          )}
        </div>
      )}

      <div className="sidebar-list" role="list">
        {sessionsQuery.isLoading && [0, 1, 2, 3, 4].map((index) => <div key={index} className="skeleton" style={{ height: 48, margin: "6px 0" }} />)}
        {!sessionsQuery.isLoading && sessions.length === 0 && (
          <div className="empty-state is-compact">
            <div className="empty-state-title">{debouncedSearch ? "没有找到匹配的会话" : archivedView ? "没有已归档的会话" : "这里还没有会话"}</div>
          </div>
        )}
        {groups.map((group) => (
          <div key={group.key} role="group" aria-label={group.label}>
            <div className="session-group-title">
              {group.label}
              <span className="count">{group.sessions.length}</span>
            </div>
            {group.sessions.map((session) => {
              const archived = !!session.archived_at;
              const checked = selected.has(session.id);
              const owner = scope === "all" && session.owner_id !== userId ? ownerNames.get(session.owner_id) ?? "其他成员" : null;
              return (
                <div
                  key={session.id}
                  role="listitem"
                  className={`session-item ${session.kind === "chat" ? "" : "is-task"} ${activeId === session.id ? "is-selected" : ""} ${checked ? "is-checked" : ""} ${archived ? "is-archived" : ""}`}
                  onClick={(event) => {
                    if (selectMode) toggleSelect(session, event.shiftKey);
                    else if (event.ctrlKey || event.metaKey) toggleSelect(session);
                    else open(session);
                  }}
                  onDoubleClick={() => !selectMode && !archived && setRenaming(session)}
                  onContextMenu={(event) => onContextMenu(event, session)}
                  onKeyDown={(event) => {
                    if (event.key === "F2" && !archived) setRenaming(session);
                    if (event.key === "Delete") {
                      if (selectMode) removeSelected();
                      else actions.remove(session);
                    }
                    if (event.key === " " && selectMode) {
                      event.preventDefault();
                      toggleSelect(session);
                    }
                    if (event.key === "Enter") {
                      if (selectMode) toggleSelect(session);
                      else open(session);
                    }
                    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
                      event.preventDefault();
                      focusSibling(event.currentTarget, event.key === "ArrowDown" ? 1 : -1);
                    }
                  }}
                  tabIndex={0}
                  aria-current={activeId === session.id ? "page" : undefined}
                  aria-selected={selectMode ? checked : undefined}
                >
                  <Checkbox className="session-check" checked={checked} onClick={(event) => event.stopPropagation()} onChange={() => toggleSelect(session)} aria-label="选择会话" />
                  <SessionStatus status={session.last_status} />
                  <span className={`session-item-icon ${session.kind === "chat" ? "" : "is-task"}`}>{session.kind === "chat" ? <MessageOutlined /> : <FileAddOutlined />}</span>
                  {session.kind !== "chat" && (
                    <span className="session-item-kind is-task" title="任务会话">
                      任务
                    </span>
                  )}
                  {renaming?.id === session.id ? (
                    <input
                      className="session-rename-input"
                      autoFocus
                      defaultValue={session.title}
                      maxLength={300}
                      onClick={(event) => event.stopPropagation()}
                      onKeyDown={(event) => {
                        if (event.key === "Enter") commitRename((event.target as HTMLInputElement).value);
                        if (event.key === "Escape") setRenaming(null);
                      }}
                      onBlur={(event) => commitRename(event.target.value)}
                      aria-label="会话标题"
                    />
                  ) : (
                    <span className="session-item-title" title={owner ? `${session.title} · ${owner}` : session.title}>
                      {session.title}
                    </span>
                  )}
                  {owner && <span className="session-owner">{owner}</span>}
                  {session.pinned_at && <PushpinFilled style={{ fontSize: 11, color: "var(--brand-text)", flexShrink: 0 }} aria-label="已置顶" />}
                  <span className="session-item-time">{relativeTime(session.updated_at)}</span>
                  <span className="session-item-actions" onClick={(event) => event.stopPropagation()}>
                    {archived ? (
                      <Tooltip title="取消归档">
                        <Button type="text" icon={<UndoOutlined />} onClick={() => void actions.bulkUnarchive([session])} aria-label="取消归档" />
                      </Tooltip>
                    ) : (
                      <Tooltip title="更多">
                        <Button type="text" icon={<MoreOutlined />} onClick={(event) => onContextMenu(event, session)} aria-label="更多操作" />
                      </Tooltip>
                    )}
                  </span>
                </div>
              );
            })}
          </div>
        ))}
      </div>

      <div className="sidebar-footer">
        <button
          type="button"
          className={`sidebar-footer-button ${archivedView ? "is-active" : ""}`}
          onClick={() => switchView(archivedView ? "active" : "archived")}
          aria-pressed={archivedView}
          title={archivedView ? "回到对话列表" : "查看已归档的会话"}
        >
          {archivedView ? <MoreOutlined /> : <InboxOutlined />}
          <span className="sidebar-footer-label">{archivedView ? "回到对话列表" : "已归档的会话"}</span>
          <span className="sidebar-footer-count">{archivedCount.data?.total ?? 0}</span>
        </button>
        <Tooltip title="工作区说明与技能">
          <button type="button" className="sidebar-footer-icon" onClick={() => setContextTarget(workspaceId ?? workspaceList[0]?.id ?? null)} aria-label="工作区说明与技能">
            <ReadOutlined />
          </button>
        </Tooltip>
      </div>

      {contextMenu.element}
      <WorkspaceContextModal workspaceId={contextTarget} onClose={() => setContextTarget(null)} />
      {onResizeStart && (
        <div
          className="resize-handle"
          role="separator"
          aria-orientation="vertical"
          aria-label="拖动调整会话列表宽度"
          onMouseDown={onResizeStart}
        />
      )}
    </aside>
  );
}
