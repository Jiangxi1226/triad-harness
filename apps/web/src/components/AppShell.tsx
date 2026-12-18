import { useState, type CSSProperties, type MouseEvent as ReactMouseEvent } from "react";
import { Outlet } from "react-router-dom";
import { ActivityBar } from "./ActivityBar";
import { SessionSidebar } from "./SessionSidebar";
import { useGlobalShortcuts } from "../hooks/useGlobalShortcuts";
import { useMediaQuery } from "../hooks/useMediaQuery";
import { useUiStore } from "../stores/ui";

/** 窗口窄于这个宽度时不再显示会话列表，把宽度留给内容（与 index.css 里 .shell.is-narrow 的断点一致）。 */
const NARROW_QUERY = "(max-width: 800px)";

type ResizeKind = "nav" | "sidebar";

export function AppShell() {
  useGlobalShortcuts();
  const sidebarCollapsed = useUiStore((state) => state.sidebarCollapsed);
  const navExpanded = useUiStore((state) => state.navExpanded);
  const navWidth = useUiStore((state) => state.navWidth);
  const sidebarWidth = useUiStore((state) => state.sidebarWidth);
  const setNavWidth = useUiStore((state) => state.setNavWidth);
  const setSidebarWidth = useUiStore((state) => state.setSidebarWidth);
  const narrow = useMediaQuery(NARROW_QUERY);
  const [drag, setDrag] = useState<{ kind: ResizeKind; width: number } | null>(null);

  const startResize = (kind: ResizeKind, event: ReactMouseEvent) => {
    event.preventDefault();
    event.stopPropagation();
    const startX = event.clientX;
    const startWidth = kind === "sidebar" ? sidebarWidth : navWidth;
    const min = kind === "sidebar" ? 240 : 180;
    // 与 index.css 中 .sidebar / .activity-bar.is-expanded 的宽度上限保持一致，避免把主内容区挤没
    const max = kind === "sidebar"
      ? Math.min(520, Math.max(240, Math.floor(window.innerWidth * 0.36)))
      : Math.min(360, Math.max(180, Math.floor(window.innerWidth * 0.26)));
    let last = startWidth;
    const onMove = (moveEvent: MouseEvent) => {
      last = Math.round(Math.min(max, Math.max(min, startWidth + moveEvent.clientX - startX)));
      setDrag({ kind, width: last });
    };
    const onUp = () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      document.body.classList.remove("is-resizing");
      setDrag(null);
      if (last === startWidth) return;
      if (kind === "sidebar") setSidebarWidth(last);
      else setNavWidth(last);
    };
    document.body.classList.add("is-resizing");
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  const liveSidebarWidth = drag?.kind === "sidebar" ? drag.width : sidebarWidth;
  const liveNavWidth = drag?.kind === "nav" ? drag.width : navWidth;
  const shellVars = {
    "--sidebar-w": `${liveSidebarWidth}px`,
    "--nav-w": `${liveNavWidth}px`,
  } as CSSProperties;

  return (
    <div className={`shell ${narrow ? "is-narrow" : ""}`} style={shellVars}>
      <ActivityBar narrow={narrow} onResizeStart={navExpanded ? (event) => startResize("nav", event) : undefined} />
      {!sidebarCollapsed && !narrow && <SessionSidebar onResizeStart={(event) => startResize("sidebar", event)} />}
      <div className="shell-main">
        <Outlet />
      </div>
    </div>
  );
}
