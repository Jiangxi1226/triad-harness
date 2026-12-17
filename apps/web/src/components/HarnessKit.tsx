import { useCallback, useEffect, useState, type ReactNode } from "react";
import { Button } from "antd";
import { ReloadOutlined } from "@ant-design/icons";
import { request, showApiError, type HttpMethod } from "../api/client";
import { feedback } from "../lib/feedback";
import { ErrorState, PageHeader } from "./States";
import type { Tone } from "./Tone";

export const HARNESS_API = "/v1/harness";

export interface HarnessState<T> {
  data: T | null;
  loading: boolean;
  error: unknown;
  reload: () => void;
}

/** 轻量 GET 数据钩子：进入页面加载一次，写操作后可手动 reload。 */
export function useHarness<T>(path: string, enabled = true): HarnessState<T> {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const load = useCallback(() => {
    if (!enabled) return;
    setLoading(true);
    request<T>(path)
      .then((result) => {
        setData(result);
        setError(null);
      })
      .catch((err) => {
        setError(err);
        showApiError(err);
      })
      .finally(() => setLoading(false));
  }, [path, enabled]);
  useEffect(() => {
    load();
  }, [load]);
  return { data, loading, error, reload: load };
}

/** 统一写操作：返回创建/更新结果，失败返回 null 并提示错误。 */
export function useHarnessWrite() {
  const [busy, setBusy] = useState<string | null>(null);
  const run = useCallback(async (key: string, path: string, method: HttpMethod, body?: unknown, okText = "已保存") => {
    setBusy(key);
    try {
      const result = await request<unknown>(path, { method, body });
      feedback.success(okText);
      return result;
    } catch (error) {
      showApiError(error);
      return null;
    } finally {
      setBusy(null);
    }
  }, []);
  return { busy, run };
}

export function HarnessPage({
  title,
  description,
  loading,
  error,
  onReload,
  extra,
  children,
}: {
  title: string;
  description: string;
  loading?: boolean;
  error?: unknown;
  onReload?: () => void;
  extra?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="page-body is-narrow">
      <div className="page-stack">
        <PageHeader
          title={title}
          description={description}
          extra={
            <>
              {extra}
              {onReload && (
                <Button size="small" icon={<ReloadOutlined />} loading={loading} onClick={onReload} aria-label="刷新">
                  刷新
                </Button>
              )}
            </>
          }
        />
        {error ? <ErrorState title="加载失败" error={error} onRetry={onReload} /> : children}
      </div>
    </div>
  );
}

export function Panel({
  title,
  extra,
  children,
  className,
}: {
  title: ReactNode;
  extra?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`panel anim-fade-up ${className ?? ""}`}>
      <div className="panel-head">
        <span className="panel-head-title">{title}</span>
        {extra}
      </div>
      <div className="panel-body">{children}</div>
    </section>
  );
}

export function StatCards({ items }: { items: { label: string; value: ReactNode; hint?: string }[] }) {
  return (
    <div className="stat-grid" style={{ gridTemplateColumns: `repeat(${Math.min(items.length, 4)}, minmax(0, 1fr))`, gap: 12 }}>
      {items.map((item) => (
        <div key={item.label} className="stat-card" style={{ padding: "12px 16px" }}>
          <div className="stat-card-label">{item.label}</div>
          <div className="stat-card-value">{item.value}</div>
          {item.hint && <div className="text-tertiary" style={{ fontSize: 12 }}>{item.hint}</div>}
        </div>
      ))}
    </div>
  );
}

export function decisionTone(decision?: string): Tone {
  if (decision === "deny" || decision === "error" || decision === "fail" || decision === "failed") return "error";
  if (decision === "ask" || decision === "warn" || decision === "review") return "warning";
  if (decision === "allow" || decision === "ok" || decision === "pass" || decision === "succeeded") return "success";
  return "neutral";
}

export function riskTone(risk?: string): Tone {
  if (risk === "destructive") return "error";
  if (risk === "write") return "warning";
  if (risk === "openWorld") return "purple";
  if (risk === "read") return "info";
  return "neutral";
}

export function JsonText({ value, maxHeight = 260 }: { value: unknown; maxHeight?: number }) {
  const text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
  return (
    <pre
      className="mono"
      style={{
        margin: 0, padding: 10, borderRadius: 8, background: "var(--hover-2)", color: "var(--text-2)",
        fontSize: 12, lineHeight: 1.55, whiteSpace: "pre-wrap", wordBreak: "break-word",
        maxHeight, overflow: "auto",
      }}
    >
      {text || "（空）"}
    </pre>
  );
}

export function parseJsonInput(text: string, label = "JSON"): unknown {
  const trimmed = text.trim();
  if (!trimmed) return {};
  try {
    return JSON.parse(trimmed);
  } catch {
    throw new Error(`${label} 不是合法的 JSON`);
  }
}

export function formatTime(value?: string | number | null): string {
  if (value === null || value === undefined || value === "") return "-";
  const date = typeof value === "number" ? new Date(value < 1e12 ? value * 1000 : value) : new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleString("zh-CN", { hour12: false });
}

export function shortId(value?: string | null, len = 8): string {
  if (!value) return "-";
  return value.length > len ? value.slice(0, len) : value;
}
