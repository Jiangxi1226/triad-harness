import { useEffect } from "react";
import { useUiStore } from "../stores/ui";

/** 全局快捷键：Ctrl/Cmd+K 搜索会话，Ctrl/Cmd+B 收起或展开侧栏，Ctrl/Cmd+I 打开或收起详情面板，Ctrl/Cmd+Shift+F 新对话。 */
export function useGlobalShortcuts() {
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey) || event.altKey) return;
      const key = event.key.toLowerCase();
      if (key === "k") {
        event.preventDefault();
        const store = useUiStore.getState();
        if (store.sidebarCollapsed) store.setSidebarCollapsed(false);
        window.setTimeout(() => document.querySelector<HTMLInputElement>(".sidebar-head input")?.focus(), 50);
      } else if (key === "b") {
        event.preventDefault();
        const store = useUiStore.getState();
        store.setSidebarCollapsed(!store.sidebarCollapsed);
      } else if (key === "i") {
        event.preventDefault();
        const store = useUiStore.getState();
        store.setDetailPanelOpen(!store.detailPanelOpen);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);
}
