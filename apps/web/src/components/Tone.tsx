import type { ReactNode } from "react";

export type Tone = "neutral" | "info" | "success" | "warning" | "error" | "accent" | "brand" | "purple";

const TONE_COLOR: Record<Tone, string> = {
  neutral: "var(--text-2)",
  info: "var(--accent)",
  success: "var(--success)",
  warning: "var(--warning)",
  error: "var(--error)",
  accent: "var(--accent)",
  brand: "var(--brand-text)",
  purple: "var(--purple)",
};

const TONE_BG: Record<Tone, string> = {
  neutral: "var(--hover-2)",
  info: "var(--hover-2)",
  success: "var(--success-soft)",
  warning: "var(--warning-soft)",
  error: "var(--error-soft)",
  accent: "var(--accent-soft)",
  brand: "var(--success-soft)",
  purple: "var(--purple-soft)",
};

export function toneColor(tone: Tone) {
  return TONE_COLOR[tone] ?? TONE_COLOR.neutral;
}

export function toneBackground(tone: Tone) {
  return TONE_BG[tone] ?? TONE_BG.neutral;
}

interface PillProps {
  tone?: Tone;
  dot?: boolean;
  pulse?: boolean;
  children: ReactNode;
  size?: "small" | "middle";
}

/** 轻量标签：小圆点 + 文字，不用实心底色，列表里更安静 */
export function Pill({ tone = "neutral", dot = true, pulse = false, children, size = "small" }: PillProps) {
  return (
    <span className="pill" style={{ color: toneColor(tone), fontSize: size === "small" ? 12 : 13 }}>
      {dot && <span className={`status-dot ${pulse ? "is-live" : ""}`} style={{ background: toneColor(tone) }} />}
      {children}
    </span>
  );
}

/** 实底色块标签：用于表格里的状态列 */
export function Chip({ tone = "neutral", children }: { tone?: Tone; children: ReactNode }) {
  return (
    <span className="chip" style={{ color: toneColor(tone), background: toneBackground(tone) }}>
      {children}
    </span>
  );
}
