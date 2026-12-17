import { create } from "zustand";
import { persist } from "zustand/middleware";
import type { ApprovalPolicy } from "../api/types";
import { applyPalette, type ThemeMode } from "../theme/tokens";

export type ThemePreference = "light" | "dark" | "system";

export interface OpenTab {
  sessionId: string;
  title: string;
  kind: "task" | "chat";
}

interface UiState {
  themePreference: ThemePreference;
  resolvedTheme: ThemeMode;
  sidebarCollapsed: boolean;
  /** 左侧菜单展开成带文字的宽栏；与会话列表各自独立展开 */
  navExpanded: boolean;
  /** 菜单与会话列表的宽度，可拖拽调整并记住 */
  navWidth: number;
  sidebarWidth: number;
  detailPanelOpen: boolean;
  detailTab: string;
  approvalPolicy: ApprovalPolicy;
  /** 联网搜索：允许运行时调用 web_search / web_fetch */
  webSearch: boolean;
  /** 计划模式：先出计划，确认后再执行 */
  planMode: boolean;
  tabs: OpenTab[];
  activeSessionId: string | null;
  setThemePreference: (preference: ThemePreference) => void;
  toggleTheme: () => void;
  setSidebarCollapsed: (collapsed: boolean) => void;
  setNavExpanded: (expanded: boolean) => void;
  setNavWidth: (width: number) => void;
  setSidebarWidth: (width: number) => void;
  setDetailPanelOpen: (open: boolean) => void;
  setDetailTab: (tab: string) => void;
  setApprovalPolicy: (policy: ApprovalPolicy) => void;
  setWebSearch: (enabled: boolean) => void;
  setPlanMode: (enabled: boolean) => void;
  openSession: (tab: OpenTab) => void;
  closeTab: (sessionId: string) => void;
  closeOtherTabs: (sessionId: string) => void;
  closeAllTabs: () => void;
  renameTab: (sessionId: string, title: string) => void;
  dropClosedSessions: (ids: string[]) => void;
}

const MAX_TABS = 8;

function resolve(preference: ThemePreference): ThemeMode {
  if (preference === "system") {
    return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  return preference;
}

const saved = readSaved();
const initialTheme = resolve(saved?.themePreference ?? "light");
applyPalette(initialTheme);

function readSaved(): { themePreference?: ThemePreference } | null {
  try {
    const raw = localStorage.getItem("ui-preferences");
    return raw ? (JSON.parse(raw) as { themePreference?: ThemePreference }) : null;
  } catch {
    return null;
  }
}

export const useUiStore = create<UiState>()(
  persist(
    (set, get) => ({
      themePreference: saved?.themePreference ?? "light",
      resolvedTheme: initialTheme,
      sidebarCollapsed: false,
      navExpanded: false,
      navWidth: 228,
      sidebarWidth: 316,
      detailPanelOpen: false,
      detailTab: "files",
      approvalPolicy: "on-request",
      webSearch: true,
      planMode: false,
      tabs: [],
      activeSessionId: null,

      setThemePreference: (preference) => {
        const resolvedTheme = resolve(preference);
        applyPalette(resolvedTheme);
        set({ themePreference: preference, resolvedTheme });
      },
      toggleTheme: () => {
        const next: ThemeMode = get().resolvedTheme === "dark" ? "light" : "dark";
        applyPalette(next);
        set({ themePreference: next, resolvedTheme: next });
      },
      setSidebarCollapsed: (sidebarCollapsed) => set({ sidebarCollapsed }),
      setNavExpanded: (navExpanded) => set({ navExpanded }),
      setNavWidth: (navWidth) => set({ navWidth }),
      setSidebarWidth: (sidebarWidth) => set({ sidebarWidth }),
      setDetailPanelOpen: (detailPanelOpen) => set({ detailPanelOpen }),
      setDetailTab: (detailTab) => set({ detailTab }),
      setApprovalPolicy: (approvalPolicy) => set({ approvalPolicy }),
      setWebSearch: (webSearch) => set({ webSearch }),
      setPlanMode: (planMode) => set({ planMode }),
      openSession: (tab) =>
        set((state) => {
          const exists = state.tabs.some((item) => item.sessionId === tab.sessionId);
          const tabs = exists
            ? state.tabs.map((item) => (item.sessionId === tab.sessionId ? { ...item, title: tab.title || item.title } : item))
            : [...state.tabs.slice(-(MAX_TABS - 1)), tab];
          return { tabs, activeSessionId: tab.sessionId, sidebarCollapsed: false };
        }),
      closeTab: (sessionId) =>
        set((state) => {
          const index = state.tabs.findIndex((item) => item.sessionId === sessionId);
          if (index < 0) return state;
          const tabs = state.tabs.filter((item) => item.sessionId !== sessionId);
          const activeSessionId =
            state.activeSessionId === sessionId ? (tabs[Math.min(index, tabs.length - 1)]?.sessionId ?? null) : state.activeSessionId;
          return { tabs, activeSessionId };
        }),
      closeOtherTabs: (sessionId) =>
        set((state) => ({
          tabs: state.tabs.filter((item) => item.sessionId === sessionId),
          activeSessionId: sessionId,
        })),
      closeAllTabs: () => set({ tabs: [], activeSessionId: null }),
      renameTab: (sessionId, title) =>
        set((state) => ({ tabs: state.tabs.map((item) => (item.sessionId === sessionId ? { ...item, title } : item)) })),
      dropClosedSessions: (ids) =>
        set((state) => {
          const tabs = state.tabs.filter((item) => !ids.includes(item.sessionId));
          return { tabs, activeSessionId: state.activeSessionId && ids.includes(state.activeSessionId) ? null : state.activeSessionId };
        }),
    }),
    {
      name: "ui-preferences",
      partialize: (state) => ({ themePreference: state.themePreference, sidebarCollapsed: state.sidebarCollapsed, navExpanded: state.navExpanded, navWidth: state.navWidth, sidebarWidth: state.sidebarWidth, detailPanelOpen: state.detailPanelOpen, approvalPolicy: state.approvalPolicy, webSearch: state.webSearch, planMode: state.planMode }),
    },
  ),
);

if (typeof window !== "undefined" && window.matchMedia) {
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
    const state = useUiStore.getState();
    if (state.themePreference === "system") state.setThemePreference("system");
  });
}
