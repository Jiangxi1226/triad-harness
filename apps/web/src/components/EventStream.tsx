import { useEffect, useLayoutEffect, useMemo, useRef, useState, type MouseEvent as ReactMouseEvent } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { Button, Tooltip } from "antd";
import { CopyOutlined, DownloadOutlined, FilterOutlined } from "@ant-design/icons";
import type { RunEvent } from "../api/types";
import type { ConnectionState } from "../hooks/useRunEvents";
import { copyText } from "../lib/clipboard";
import { toPrettyJson } from "../lib/code";
import { formatNumber } from "../lib/format";
import { feedback } from "../lib/feedback";
import { EVENT_KIND_LABEL } from "../lib/labels";
import { divider, useContextMenu, type MenuEntry } from "./ContextMenu";
import { EventRow, exportEvents } from "./EventRow";
import { Pill, type Tone } from "./Tone";

const CONNECTION_TEXT: Record<ConnectionState, { tone: Tone; label: string }> = {
  idle: { tone: "neutral", label: "未连接" },
  loading: { tone: "accent", label: "加载中" },
  streaming: { tone: "success", label: "实时更新" },
  reconnecting: { tone: "warning", label: "重连中" },
  done: { tone: "neutral", label: "已结束" },
  failed: { tone: "error", label: "连接失败" },
};

export function ConnectionBadge({ connection }: { connection: ConnectionState }) {
  const state = CONNECTION_TEXT[connection];
  const live = connection === "loading" || connection === "streaming" || connection === "reconnecting";
  return (
    <Pill tone={state.tone} dot pulse={live}>
      {state.label}
    </Pill>
  );
}

type KindFilter = "all" | "message" | "tool" | "approval" | "status" | "error";

const FILTERS: { key: KindFilter; label: string }[] = [
  { key: "all", label: "全部" },
  { key: "message", label: "消息" },
  { key: "tool", label: "工具" },
  { key: "approval", label: "审批" },
  { key: "status", label: "状态" },
  { key: "error", label: "错误" },
];

function matches(event: RunEvent, filter: KindFilter): boolean {
  switch (filter) {
    case "message":
      return event.kind === "message" || event.kind === "reasoning" || event.kind === "stage";
    case "tool":
      return event.kind === "tool_call" || event.kind === "tool_result";
    case "approval":
      return event.kind === "approval" || event.kind === "interrupt";
    case "status":
      return event.kind === "status" || event.kind === "artifact" || event.kind === "usage" || event.kind === "citation";
    case "error":
      return event.kind === "error";
    default:
      return true;
  }
}

function filterFor(kind: string): KindFilter {
  const group: Record<string, KindFilter> = { message: "message", reasoning: "message", stage: "message", tool_call: "tool", tool_result: "tool", approval: "approval", interrupt: "approval", status: "status", artifact: "status", usage: "status", citation: "status", error: "error" };
  return group[kind] ?? "all";
}

interface Props {
  events: RunEvent[];
  connection: ConnectionState;
  height?: number | string;
  /** 行右侧不渲染过滤器与导出（嵌入到更窄的面板时） */
  bare?: boolean;
  runLabel?: string;
}

export function EventStream({ events, connection, height = 440, bare = false, runLabel = "run" }: Props) {
  const parentRef = useRef<HTMLDivElement>(null);
  const [stick, setStick] = useState(true);
  const [filter, setFilter] = useState<KindFilter>("all");
  const contextMenu = useContextMenu();
  const visible = useMemo(() => events.filter((event) => matches(event, filter)), [events, filter]);
  const virtualizer = useVirtualizer({
    count: visible.length,
    getScrollElement: () => parentRef.current,
    estimateSize: () => 40,
    overscan: 12,
  });

  const onScroll = () => {
    const element = parentRef.current;
    if (!element) return;
    setStick(element.scrollHeight - element.scrollTop - element.clientHeight < 80);
  };

  useLayoutEffect(() => {
    if (!stick) return;
    const element = parentRef.current;
    if (!element) return;
    const toBottom = () => {
      element.scrollTop = element.scrollHeight;
    };
    toBottom();
    const frame = requestAnimationFrame(toBottom);
    const second = requestAnimationFrame(toBottom);
    return () => {
      cancelAnimationFrame(frame);
      cancelAnimationFrame(second);
    };
  }, [visible.length, stick]);

  useEffect(() => {
    virtualizer.measure();
  }, [visible.length, virtualizer]);

  const onContextMenu = (event: ReactMouseEvent, item: RunEvent) => {
    const entries: Array<MenuEntry | { key: string }> = [
      { key: "copy-body", label: "复制内容", icon: <CopyOutlined />, onClick: () => void copyText(item.body).then((ok) => (ok ? feedback.success("已复制") : feedback.error("复制失败"))) },
      {
        key: "copy-json",
        label: "复制完整事件 JSON",
        icon: <CopyOutlined />,
        onClick: () => void copyText(toPrettyJson(item)).then((ok) => (ok ? feedback.success("已复制") : feedback.error("复制失败"))),
      },
      divider(),
      { key: "filter", label: `只看「${EVENT_KIND_LABEL[item.kind] ?? item.kind}」`, icon: <FilterOutlined />, onClick: () => setFilter(filterFor(item.kind)) },
      { key: "export", label: "导出全部为 NDJSON", icon: <DownloadOutlined />, onClick: () => exportEvents(events, `${runLabel}-events.ndjson`) },
    ];
    contextMenu.open(event, entries);
  };

  const scrollToLatest = () => {
    setStick(true);
    if (visible.length) virtualizer.scrollToIndex(visible.length - 1, { align: "end" });
  };

  return (
    <div style={{ border: "1px solid var(--line-1)", borderRadius: "var(--radius-md)", overflow: "hidden", background: "var(--bg-3)" }}>
      <div className="stream-toolbar">
        <ConnectionBadge connection={connection} />
        <span>
          {formatNumber(visible.length)} 条
          {filter !== "all" && ` / 共 ${formatNumber(events.length)} 条`}
        </span>
        {!bare && (
          <span className="kind-filter">
            {FILTERS.map((item) => (
              <button key={item.key} type="button" className={`kind-filter-button ${filter === item.key ? "is-active" : ""}`} onClick={() => setFilter(item.key)}>
                {item.label}
              </button>
            ))}
          </span>
        )}
        <span className="stream-toolbar-spacer" />
        <Tooltip title="导出为 NDJSON">
          <Button type="text" size="small" icon={<DownloadOutlined />} onClick={() => exportEvents(events, `${runLabel}-events.ndjson`)} aria-label="导出" />
        </Tooltip>
        {!stick && (
          <Button size="small" type="primary" onClick={scrollToLatest}>
            回到最新
          </Button>
        )}
      </div>
      <div ref={parentRef} onScroll={onScroll} style={{ overflowY: "auto", height }}>
        {visible.length === 0 ? (
          <div className="empty-state is-compact">
            <div className="empty-state-title">{events.length ? "这个筛选下没有记录" : "等待执行记录…"}</div>
          </div>
        ) : (
          <div style={{ height: virtualizer.getTotalSize(), position: "relative" }}>
            {virtualizer.getVirtualItems().map((item) => (
              <div
                key={visible[item.index].seq}
                data-index={item.index}
                ref={virtualizer.measureElement}
                style={{ position: "absolute", top: 0, left: 0, width: "100%", transform: `translateY(${item.start}px)` }}
                onContextMenu={(event) => onContextMenu(event, visible[item.index])}
              >
                <EventRow event={visible[item.index]} />
              </div>
            ))}
          </div>
        )}
      </div>
      {contextMenu.element}
    </div>
  );
}
