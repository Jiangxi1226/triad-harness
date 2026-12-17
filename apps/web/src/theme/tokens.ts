/** 设计 token：取自 Trae（ICube）明暗两套主题的色板，外加圆角、间距与动效。 */

export type ThemeMode = "light" | "dark";

export interface Palette {
  bg1: string;
  bg2: string;
  bg3: string;
  bgMenu: string;
  bgCode: string;
  text1: string;
  text2: string;
  text3: string;
  textHighlight: string;
  line1: string;
  line2: string;
  line3: string;
  hover1: string;
  hover2: string;
  hover3: string;
  brand: string;
  brandHover: string;
  brandText: string;
  onBrand: string;
  accent: string;
  accentHover: string;
  accentSoft: string;
  success: string;
  successSoft: string;
  error: string;
  errorSoft: string;
  warning: string;
  warningSoft: string;
  purple: string;
  purpleSoft: string;
  tooltipBg: string;
  tooltipText: string;
  icon: string;
  shadow1: string;
  shadow2: string;
  chart: string[];
}

export const PALETTE: Record<ThemeMode, Palette> = {
  dark: {
    bg1: "#14171f",
    bg2: "#1a1f2b",
    bg3: "#202635",
    bgMenu: "#232a3a",
    bgCode: "#0f1218",
    text1: "#d7dde8",
    text2: "#9aa6bb",
    text3: "#6b7890",
    textHighlight: "#f4f7fc",
    line1: "rgba(148, 163, 196, 0.12)",
    line2: "rgba(148, 163, 196, 0.18)",
    line3: "rgba(148, 163, 196, 0.28)",
    hover1: "rgba(148, 163, 196, 0.05)",
    hover2: "rgba(148, 163, 196, 0.09)",
    hover3: "rgba(148, 163, 196, 0.14)",
    brand: "#3b82f6",
    brandHover: "#5b9bff",
    brandText: "#6ea3ff",
    onBrand: "#ffffff",
    accent: "#60a5fa",
    accentHover: "#7db6ff",
    accentSoft: "rgba(59, 130, 246, 0.18)",
    success: "#34c38f",
    successSoft: "rgba(52, 195, 143, 0.14)",
    error: "#f26b6b",
    errorSoft: "rgba(242, 107, 107, 0.14)",
    warning: "#e0a047",
    warningSoft: "rgba(224, 160, 71, 0.16)",
    purple: "#a5b4fc",
    purpleSoft: "rgba(165, 180, 252, 0.14)",
    tooltipBg: "#e6ebf3",
    tooltipText: "#111827",
    icon: "#93a1b8",
    shadow1: "0 2px 10px rgba(0, 0, 0, 0.28)",
    shadow2: "0 18px 40px rgba(0, 0, 0, 0.44)",
    chart: ["#3b82f6", "#38bdf8", "#14b8a6", "#f59e0b", "#ef4444", "#8b5cf6", "#94a3b8", "#0ea5e9", "#22c55e"],
  },
  light: {
    bg1: "#ffffff",
    bg2: "#f4f6fa",
    bg3: "#ffffff",
    bgMenu: "#ffffff",
    bgCode: "#f3f5f9",
    text1: "#1e293b",
    text2: "#526075",
    text3: "#8792a4",
    textHighlight: "#0f172a",
    line1: "rgba(15, 23, 42, 0.08)",
    line2: "rgba(15, 23, 42, 0.14)",
    line3: "rgba(15, 23, 42, 0.24)",
    hover1: "rgba(15, 23, 42, 0.035)",
    hover2: "rgba(15, 23, 42, 0.06)",
    hover3: "rgba(15, 23, 42, 0.095)",
    brand: "#2563eb",
    brandHover: "#1d4ed8",
    brandText: "#1d4ed8",
    onBrand: "#ffffff",
    accent: "#2563eb",
    accentHover: "#1d4ed8",
    accentSoft: "rgba(37, 99, 235, 0.09)",
    success: "#16803c",
    successSoft: "rgba(22, 163, 74, 0.1)",
    error: "#dc2626",
    errorSoft: "rgba(220, 38, 38, 0.09)",
    warning: "#d97706",
    warningSoft: "rgba(217, 119, 6, 0.12)",
    purple: "#6366f1",
    purpleSoft: "rgba(99, 102, 241, 0.1)",
    tooltipBg: "#1e293b",
    tooltipText: "#ffffff",
    icon: "#8b98ad",
    shadow1: "0 1px 2px rgba(15, 23, 42, 0.05), 0 4px 12px rgba(15, 23, 42, 0.06)",
    shadow2: "0 12px 32px rgba(15, 23, 42, 0.12)",
    chart: ["#2563eb", "#0ea5e9", "#14b8a6", "#f59e0b", "#ef4444", "#8b5cf6", "#64748b", "#06b6d4", "#22c55e"],
  },
};

export const FONT_SANS = '-apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Segoe UI", sans-serif';
export const FONT_MONO = '"JetBrains Mono", "Cascadia Code", Consolas, "SFMono-Regular", "Courier New", monospace';

export const CSS_VARS: Record<keyof Omit<Palette, "chart">, string> = {
  bg1: "--bg-1",
  bg2: "--bg-2",
  bg3: "--bg-3",
  bgMenu: "--bg-menu",
  bgCode: "--bg-code",
  text1: "--text-1",
  text2: "--text-2",
  text3: "--text-3",
  textHighlight: "--text-highlight",
  line1: "--line-1",
  line2: "--line-2",
  line3: "--line-3",
  hover1: "--hover-1",
  hover2: "--hover-2",
  hover3: "--hover-3",
  brand: "--brand",
  brandHover: "--brand-hover",
  brandText: "--brand-text",
  onBrand: "--on-brand",
  accent: "--accent",
  accentHover: "--accent-hover",
  accentSoft: "--accent-soft",
  success: "--success",
  successSoft: "--success-soft",
  error: "--error",
  errorSoft: "--error-soft",
  warning: "--warning",
  warningSoft: "--warning-soft",
  purple: "--purple",
  purpleSoft: "--purple-soft",
  tooltipBg: "--tooltip-bg",
  tooltipText: "--tooltip-text",
  icon: "--icon",
  shadow1: "--shadow-1",
  shadow2: "--shadow-2",
};

export function applyPalette(mode: ThemeMode) {
  const palette = PALETTE[mode];
  const root = document.documentElement;
  root.dataset.theme = mode;
  root.style.colorScheme = mode;
  for (const [key, name] of Object.entries(CSS_VARS)) {
    root.style.setProperty(name, palette[key as keyof typeof CSS_VARS]);
  }
  palette.chart.forEach((color, index) => root.style.setProperty(`--chart-${index + 1}`, color));
}

export function cssVar(name: keyof typeof CSS_VARS) {
  return `var(${CSS_VARS[name]})`;
}

export function paletteOf(mode: ThemeMode): Palette {
  return PALETTE[mode];
}
