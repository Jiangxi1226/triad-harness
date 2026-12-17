import dayjs from "dayjs";

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return "-";
  const parsed = dayjs(value);
  return parsed.isValid() ? parsed.format("YYYY-MM-DD HH:mm:ss") : String(value);
}

export function formatTimestamp(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "-";
  return dayjs(seconds * 1000).format("HH:mm:ss");
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return "-";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = Math.max(bytes, 0);
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index += 1;
  }
  return `${index === 0 ? value : value.toFixed(value >= 100 ? 0 : 1)} ${units[index]}`;
}

export function formatDurationMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "-";
  if (ms < 1000) return `${ms} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} 秒`;
  return `${Math.floor(ms / 60_000)} 分 ${Math.round((ms % 60_000) / 1000)} 秒`;
}

export function formatDurationSeconds(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "-";
  return formatDurationMs(Math.round(seconds * 1000));
}

export function shortHash(hash: string | null | undefined, length = 12): string {
  if (!hash) return "-";
  return hash.length > length ? `${hash.slice(0, length)}…` : hash;
}

export function formatUsd(value: number | null | undefined): string {
  if (value === null || value === undefined) return "-";
  return `¥${value.toFixed(6)}`;
}

/** 金额（人民币）：小额保留 4 位，大额保留 2 位，读起来不费劲 */
export function formatMoney(value: number | null | undefined): string {
  if (value === null || value === undefined) return "-";
  if (value === 0) return "¥0";
  if (value < 0.01) return `¥${value.toFixed(4)}`;
  return `¥${value.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export function formatNumber(value: number | null | undefined): string {
  return (value ?? 0).toLocaleString("zh-CN");
}

/** token 数：1.2 万、3.4 亿 */
export function formatTokens(value: number | null | undefined): string {
  if (value === null || value === undefined) return "-";
  if (Math.abs(value) < 10_000) return value.toLocaleString("zh-CN");
  const units: [number, string][] = [
    [100_000_000, "亿"],
    [10_000, "万"],
  ];
  for (const [base, unit] of units) {
    if (Math.abs(value) >= base) return `${(value / base).toFixed(1).replace(/\.0$/, "")} ${unit}`;
  }
  return value.toLocaleString("zh-CN");
}

export function truncate(text: string | null | undefined, max = 80): string {
  const source = text ?? "";
  return source.length > max ? `${source.slice(0, max)}…` : source;
}

/** 相对时间：刚刚、5 分钟前、3 小时前、昨天 14:20、12 月 1 日、2025-03-02 */
export function relativeTime(value: string | null | undefined): string {
  if (!value) return "-";
  const time = dayjs(value);
  if (!time.isValid()) return String(value);
  const diffMinutes = dayjs().diff(time, "minute");
  if (diffMinutes < 1) return "刚刚";
  if (diffMinutes < 60) return `${diffMinutes} 分钟前`;
  const diffHours = dayjs().diff(time, "hour");
  if (diffHours < 24 && time.isSame(dayjs(), "day")) return `${diffHours} 小时前`;
  if (time.isSame(dayjs().subtract(1, "day"), "day")) return `昨天 ${time.format("HH:mm")}`;
  if (time.isSame(dayjs(), "year")) return time.format("M 月 D 日");
  return time.format("YYYY-MM-DD");
}

export function dayLabel(value: string | null | undefined): string {
  if (!value) return "-";
  const time = dayjs(value);
  if (time.isSame(dayjs(), "day")) return "今天";
  if (time.isSame(dayjs().subtract(1, "day"), "day")) return "昨天";
  return time.isSame(dayjs(), "year") ? time.format("M 月 D 日") : time.format("YYYY-MM-DD");
}

export type SessionGroup = "pinned" | "today" | "yesterday" | "week" | "month" | "older";

export const SESSION_GROUP_LABEL: Record<SessionGroup, string> = {
  pinned: "置顶",
  today: "今天",
  yesterday: "昨天",
  week: "近 7 天",
  month: "近 30 天",
  older: "更早",
};

export const SESSION_GROUP_ORDER: SessionGroup[] = ["pinned", "today", "yesterday", "week", "month", "older"];

export function sessionGroup(session: { pinned_at: string | null; updated_at: string | null }): SessionGroup {
  if (session.pinned_at) return "pinned";
  const time = dayjs(session.updated_at);
  if (!time.isValid()) return "older";
  if (time.isSame(dayjs(), "day")) return "today";
  if (time.isSame(dayjs().subtract(1, "day"), "day")) return "yesterday";
  const diffDays = dayjs().startOf("day").diff(time.startOf("day"), "day");
  if (diffDays < 7) return "week";
  if (diffDays < 30) return "month";
  return "older";
}
