import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { ApiError, request } from "../api/client";
import { EVENT_KINDS, type EventsResponse, type RunEvent, type RunStatus } from "../api/types";

export type ConnectionState = "idle" | "loading" | "streaming" | "reconnecting" | "done" | "failed";

const SNAPSHOT_PAGE = 2000;
const MAX_RETRIES = 12;
const MAX_BACKOFF_MS = 15_000;

function parseEvent(raw: unknown): RunEvent | null {
  if (typeof raw !== "string") return null;
  try {
    const value: unknown = JSON.parse(raw);
    if (!value || typeof value !== "object") return null;
    const record = value as Record<string, unknown>;
    if (typeof record.seq !== "number" || typeof record.kind !== "string") return null;
    return {
      seq: record.seq,
      kind: record.kind,
      ts: typeof record.ts === "number" ? record.ts : 0,
      agent: typeof record.agent === "string" ? record.agent : "",
      title: typeof record.title === "string" ? record.title : "",
      body: typeof record.body === "string" ? record.body : "",
      data: record.data && typeof record.data === "object" ? (record.data as Record<string, unknown>) : {},
    };
  } catch {
    return null;
  }
}

function mergeEvents(existing: RunEvent[], incoming: RunEvent[]): RunEvent[] {
  if (incoming.length === 0) return existing;
  const bySeq = new Map<number, RunEvent>();
  for (const event of existing) bySeq.set(event.seq, event);
  let changed = false;
  for (const event of incoming) {
    if (!bySeq.has(event.seq)) {
      bySeq.set(event.seq, event);
      changed = true;
    }
  }
  if (!changed) return existing;
  return Array.from(bySeq.values()).sort((a, b) => a.seq - b.seq);
}

export function useRunEvents(runId: string | undefined) {
  const queryClient = useQueryClient();
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [status, setStatus] = useState<RunStatus | null>(null);
  const [connection, setConnection] = useState<ConnectionState>("idle");
  const lastSeq = useRef(0);

  useEffect(() => {
    if (!runId) return;
    let disposed = false;
    let source: EventSource | null = null;
    let retries = 0;
    let timer: number | undefined;
    lastSeq.current = 0;
    setEvents([]);
    setStatus(null);
    setConnection("loading");

    const append = (incoming: RunEvent[]) => setEvents((previous) => mergeEvents(previous, incoming));
    const invalidate = () => {
      queryClient.invalidateQueries({ queryKey: ["run", runId] });
      queryClient.invalidateQueries({ queryKey: ["session-runs"] });
      queryClient.invalidateQueries({ queryKey: ["session-artifacts"] });
      queryClient.invalidateQueries({ queryKey: ["tool-calls"] });
      queryClient.invalidateQueries({ queryKey: ["approvals"] });
    };
    const finish = (finalStatus: string | null) => {
      if (disposed) return;
      disposed = true;
      source?.close();
      source = null;
      setConnection("done");
      if (finalStatus) setStatus(finalStatus as RunStatus);
      invalidate();
    };

    const loadSnapshot = async () => {
      for (;;) {
        const page = await request<EventsResponse>(
          `/v1/runs/${runId}/events?after=${lastSeq.current}&limit=${SNAPSHOT_PAGE}`,
        );
        if (disposed) return;
        append(page.events);
        if (page.status) setStatus(page.status);
        for (const event of page.events) {
          if (event.seq > lastSeq.current) lastSeq.current = event.seq;
        }
        if (page.last_seq > lastSeq.current) lastSeq.current = page.last_seq;
        if (page.events.length < SNAPSHOT_PAGE) return;
      }
    };

    const connect = () => {
      if (disposed) return;
      source = new EventSource(`/v1/runs/${runId}/stream?after=${lastSeq.current}`);
      source.onopen = () => {
        if (disposed) return;
        retries = 0;
        setConnection("streaming");
      };
      const onEvent = (event: Event) => {
        const parsed = parseEvent((event as MessageEvent).data);
        if (!parsed) return;
        if (parsed.seq > lastSeq.current) lastSeq.current = parsed.seq;
        append([parsed]);
        if (parsed.kind === "status" && parsed.body) setStatus(parsed.body as RunStatus);
        if (parsed.kind === "status" || parsed.kind === "artifact" || parsed.kind === "approval") invalidate();
      };
      for (const kind of EVENT_KINDS) source.addEventListener(kind, onEvent);
      source.addEventListener("eof", (event: Event) => {
        const payload: unknown = JSON.parse((event as MessageEvent).data);
        const finalStatus =
          payload && typeof payload === "object" && typeof (payload as { status?: unknown }).status === "string"
            ? (payload as { status: string }).status
            : null;
        finish(finalStatus);
      });
      source.onerror = () => {
        if (disposed) return;
        source?.close();
        source = null;
        retries += 1;
        if (retries > MAX_RETRIES) {
          disposed = true;
          setConnection("failed");
          return;
        }
        setConnection("reconnecting");
        timer = window.setTimeout(connect, Math.min(1000 * 2 ** (retries - 1), MAX_BACKOFF_MS));
      };
    };

    const start = async () => {
      try {
        await loadSnapshot();
      } catch (error) {
        if (disposed) return;
        if (error instanceof ApiError && error.status >= 400 && error.status < 500) {
          disposed = true;
          setConnection("failed");
          return;
        }
      }
      connect();
    };
    void start();

    return () => {
      disposed = true;
      if (timer !== undefined) window.clearTimeout(timer);
      source?.close();
    };
  }, [runId, queryClient]);

  return { events, status, connection };
}
