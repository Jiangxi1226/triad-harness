import { Fragment, useMemo, useState } from "react";
import { ThunderboltOutlined } from "@ant-design/icons";
import type { RunEvent } from "../api/types";
import { toPrettyJson, tryFormatJson } from "../lib/code";
import { formatNumber, formatTimestamp, formatUsd, truncate } from "../lib/format";
import { EVENT_KIND_LABEL, EVENT_KIND_TONE, runStatusLabel } from "../lib/labels";
import { toneBackground, toneColor, type Tone } from "./Tone";
import { JsonEditor } from "./JsonEditor";
import { Markdown } from "./Markdown";

export function eventHeadline(event: RunEvent): string {
  if (event.kind === "status") return runStatusLabel(event.body);
  if (event.kind === "usage") {
    const data = event.data as { prompt_tokens?: unknown; completion_tokens?: unknown };
    return `输入 ${formatNumber(Number(data.prompt_tokens ?? 0))} · 输出 ${formatNumber(Number(data.completion_tokens ?? 0))} token`;
  }
  return truncate(event.body.replace(/\s+/g, " "), 160);
}

/** 把执行记录导出为 NDJSON，便于离线排查或对接日志平台 */
export function exportEvents(events: RunEvent[], filename: string) {
  const blob = new Blob([events.map((event) => JSON.stringify(event)).join("\n")], { type: "application/x-ndjson" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function EventRow({ event, defaultOpen = false }: { event: RunEvent; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  const tone = (EVENT_KIND_TONE[event.kind] ?? "neutral") as Tone;
  const formatted = useMemo(() => tryFormatJson(event.body), [event.body]);
  const showTitle = ["error", "approval", "artifact", "interrupt", "citation", "stage"].includes(event.kind) && !!event.title;
  const sources = event.kind === "citation" ? ((event.data as { sources?: { title?: string; url?: string; source?: string }[] }).sources ?? []) : [];

  return (
    <div
      className="event-row"
      onClick={() => setOpen((value) => !value)}
      role="button"
      tabIndex={0}
      aria-expanded={open}
      onKeyDown={(keyboard) => {
        if (keyboard.key === "Enter" || keyboard.key === " ") {
          keyboard.preventDefault();
          setOpen((value) => !value);
        }
      }}
    >
      <span className="event-kind" style={{ color: toneColor(tone), background: toneBackground(tone) }}>
        {EVENT_KIND_LABEL[event.kind] ?? event.kind}
      </span>
      <div className="event-main">
        {showTitle && (
          <div className="event-title" style={event.kind === "error" ? { color: "var(--error)" } : undefined}>
            {event.title}
          </div>
        )}
        {event.kind === "status" && event.data?.detail ? <div className="event-summary">{String(event.data.detail)}</div> : null}        {event.kind !== "status" && <div className="event-summary">{eventHeadline(event)}</div>}
      </div>
      <span className="event-meta">
        {event.kind === "usage" && <ThunderboltOutlined style={{ marginRight: 4, color: "var(--success)" }} />}
        #{event.seq} · {formatTimestamp(event.ts)}
      </span>
      {open && (
        <div className="event-detail" onClick={(click) => click.stopPropagation()}>
          {event.kind === "message" || event.kind === "reasoning" || event.kind === "stage" ? (
            <div style={{ padding: 12 }}>
              <Markdown>{event.body}</Markdown>
            </div>
          ) : event.kind === "citation" ? (
            <div style={{ padding: 12, display: "grid", gap: 8 }}>
              {sources.map((item) => (
                <a key={item.url} href={item.url} target="_blank" rel="noreferrer noopener" className="citation-row">
                  <span className="citation-title">{item.title || item.url}</span>
                  <span className="citation-source">{item.source || item.url}</span>
                </a>
              ))}
            </div>
          ) : event.kind === "usage" ? (
            <div className="mono" style={{ padding: 12, display: "grid", gridTemplateColumns: "auto 1fr", gap: "4px 16px", fontSize: 12 }}>
              {Object.entries(event.data).map(([key, value]) => (
                <Fragment key={key}>
                  <span style={{ color: "var(--text-3)" }}>{key}</span>
                  <span>{key === "cost_usd" ? formatUsd(Number(value)) : typeof value === "object" ? toPrettyJson(value) : String(value)}</span>
                </Fragment>
              ))}
            </div>
          ) : (
            <JsonEditor value={formatted?.value ?? event.body} language={formatted ? "json" : "plaintext"} height={280} />
          )}
        </div>
      )}
    </div>
  );
}
