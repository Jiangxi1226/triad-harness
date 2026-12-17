import { useEffect, useLayoutEffect, useMemo, useRef, useState, type DragEvent, type MouseEvent as ReactMouseEvent, type ReactNode } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useQueries } from "@tanstack/react-query";
import { Button, Dropdown, Input, Tooltip } from "antd";
import {
  ApartmentOutlined,
  ArrowDownOutlined,
  CheckCircleFilled,
  ClockCircleOutlined,
  CloseCircleFilled,
  CloseOutlined,
  CodeOutlined,
  CommentOutlined,
  CopyOutlined,
  DownOutlined,
  EditOutlined,
  ExportOutlined,
  FileDoneOutlined,
  FileTextOutlined,
  FolderOpenOutlined,
  GlobalOutlined,
  InboxOutlined,
  LoadingOutlined,
  MessageOutlined,
  MoreOutlined,
  ProfileOutlined,
  PushpinOutlined,
  RightOutlined,
  RobotOutlined,
  SaveOutlined,
  TableOutlined,
  ThunderboltOutlined,
  ToolOutlined,
  UndoOutlined,
  UserOutlined,
} from "@ant-design/icons";
import { ApiError, request, showApiError } from "../api/client";
import {
  useCancelRun,
  useCatalog,
  useCreateRun,
  useCreateSession,
  useDeleteSessionFile,
  useModels,
  useRun,
  useSession,
  useSessionArtifacts,
  useSessionFiles,
  useSessionRuns,
  useUploadFile,
  useWorkspaces,
} from "../api/queries";
import type { Approval, Artifact, EventsResponse, Run, RunEvent, RunStatus, Session, SessionFile } from "../api/types";
import { ApprovalCard } from "../components/ApprovalCard";
import { useArtifactPreview } from "../components/ArtifactPreview";
import { BrandMark } from "../components/BrandMark";
import { ClarifyCard } from "../components/ClarifyCard";
import { AskCard, type AskQuestion } from "../components/AskCard";
import { DEFAULT_RUNTIME, Composer } from "../components/Composer";
import { divider, useContextMenu } from "../components/ContextMenu";
import { DetailPanel } from "../components/DetailPanel";
import { Markdown } from "../components/Markdown";
import { PLATFORM_MODEL_ID } from "../components/ModelSelect";
import { PageLoading } from "../components/RequireAuth";
import { ErrorState } from "../components/States";
import { RunStatusTag, statusHint } from "../components/StatusTags";
import { ThinkingBlock } from "../components/ThinkingBlock";
import { useSessionActions } from "../hooks/useSessionActions";
import { useRunEvents } from "../hooks/useRunEvents";
import { useCan } from "../lib/can";
import { isDeliverableArtifact } from "../lib/artifacts";
import { shouldClarify } from "../lib/clarify";
import { copyText } from "../lib/clipboard";
import { explainError } from "../lib/errors";
import { formatBytes, formatDurationSeconds, formatMoney, formatTokens, truncate } from "../lib/format";
import { feedback } from "../lib/feedback";
import { useIdempotencyKey } from "../lib/id";
import { toolLabel } from "../lib/labels";
import { useModelStore } from "../stores/models";
import { useUiStore } from "../stores/ui";

const MAX_UPLOAD_BYTES = 512 * 1024 * 1024;

type Tone = "success" | "error" | "warning" | "neutral";

interface ToolEntry {
  key: string;
  name: string;
  args: string;
  result?: string;
  failed?: boolean;
}

/** 过程里的一步：一次工具调用、一句阶段反馈、一句过程说明，或子任务发回的消息 */
type Step =
  | { key: string; kind: "tool"; tool: ToolEntry }
  | { key: string; kind: "note"; text: string }
  | { key: string; kind: "subagent"; text: string }
  | { key: string; kind: "stage"; text: string }
  | { key: string; kind: "message"; text: string };

interface Source {
  title: string;
  url: string;
  snippet?: string;
  source?: string;
}

interface QueuedMessage {
  id: string;
  text: string;
}

type RunItem =
  | { key: string; type: "user"; runId: string; text: string }
  | { key: string; type: "thinking"; runId: string; thoughts: string[]; live: boolean }
  | { key: string; type: "process"; runId: string; steps: Step[]; latest: string }
  | { key: string; type: "assistant"; runId: string; text: string; streaming: boolean }
  | { key: string; type: "sources"; runId: string; sources: Source[] }
  | { key: string; type: "ask"; runId: string; ask: AskQuestion; seq: number }
  | { key: string; type: "approval"; runId: string; approval: Approval }
  | { key: string; type: "typing"; runId: string; status: RunStatus }
  | {
      key: string;
      type: "footer";
      runId: string;
      tone: Tone;
      title: string;
      desc: string;
      errorDetail?: string;
      errorHint?: string;
      artifacts: Artifact[];
      answer: string;
      run: Run;
    };

const CLOSING: Record<string, { tone: Tone; title: string }> = {
  done: { tone: "success", title: "已完成" },
  needs_fix: { tone: "warning", title: "未通过验收，需要修复" },
  error: { tone: "error", title: "执行失败" },
  rejected: { tone: "error", title: "已被拒绝，运行结束" },
  cancelled: { tone: "neutral", title: "已取消" },
  expired: { tone: "warning", title: "等待确认超时，运行已结束" },
};

const LIVE_STATUSES = new Set(["queued", "running", "paused"]);

function isFailed(text: string) {
  return /^(error|traceback|exception)\b/i.test(text.trim());
}

function parseArgs(body: string): Record<string, unknown> {
  try {
    const parsed: unknown = JSON.parse(body);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? (parsed as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}

/** 工具参数的一句话摘要：优先显示它操作的文件、执行的命令 */
function toolSummary(args: Record<string, unknown>): string {
  for (const key of ["file_path", "path", "command", "pattern", "description", "message"]) {
    if (typeof args[key] === "string") return args[key] as string;
  }
  return "";
}

/** 把一次运行的事件流整理成对话时间线：提问 → 思考过程 → 执行过程 → 回答 → 结尾说明 */
function buildRunItems(run: Run, events: RunEvent[], approvals: Approval[], artifacts: Artifact[], liveStatus: RunStatus | null): RunItem[] {
  const items: RunItem[] = [];
  const prefix = run.id;
  const input = run.input.trim();
  items.push({ key: `${prefix}-input`, type: "user", runId: run.id, text: run.input });

  const steps: Step[] = [];
  const thoughts: { key: string; text: string }[] = [];
  const asks: { key: string; ask: AskQuestion; seq: number }[] = [];
  const sources = new Map<string, Source>();
  let answerIndex = -1; // 最后一条主智能体消息的位置：收尾时它单独拿出来当回答
  let finishMessage = ""; // OpenHands 把结论放在 finish 工具的参数里，不发消息事件
  let latest = "";
  let usage = { prompt: 0, completion: 0, cost: 0 };
  let errorMessage = "";
  let errorDetail = "";

  const rememberThought = (key: string, text: string) => {
    const value = text.trim();
    if (!value) return;
    thoughts.push({ key, text: value });
    latest = truncate(value.replace(/\s+/g, " "), 60);
  };

  for (const event of events) {
    if (event.kind === "reasoning") {
      rememberThought(`${prefix}-r-${event.seq}`, event.body);
      continue;
    }
    if (event.kind === "stage") {
      const text = event.body.trim();
      if (text) {
        // 阶段反馈与工具调用按事件顺序放进同一条执行过程，展开后可以看完整脉络
        steps.push({ key: `${prefix}-${event.seq}`, kind: "stage", text });
        latest = truncate(text.replace(/\s+/g, " "), 60);
      }
      continue;
    }
    if (event.kind === "ask") {
      const data = event.data as { question?: string; options?: { id?: string; label?: string }[]; multiple?: boolean; allow_custom?: boolean };
      const options = (data.options ?? []).filter((item) => item?.label).map((item) => ({ id: item.id, label: String(item.label) }));
      const question = String(data.question || event.body || "").trim();
      if (question) {
        asks.push({
          key: `${prefix}-ask-${event.seq}`,
          seq: event.seq,
          ask: { question, options, multiple: !!data.multiple, allow_custom: data.allow_custom !== false },
        });
        latest = truncate(question.replace(/\s+/g, " "), 60);
      }
      continue;
    }
    if (event.kind === "citation") {
      const data = event.data as { sources?: Source[] };
      for (const item of data.sources ?? []) {
        if (item?.url && !sources.has(item.url)) sources.set(item.url, item);
      }
      continue;
    }
    if (event.kind === "tool_call") {
      const tool: ToolEntry = { key: `${prefix}-${event.seq}`, name: event.title, args: event.body };
      steps.push({ key: tool.key, kind: "tool", tool });
      const args = parseArgs(event.body);
      if (event.title === "finish" && typeof args.message === "string" && args.message.trim()) finishMessage = args.message.trim();
      const summary = toolSummary(args).replace(/\s+/g, " ");
      latest = `${toolLabel(event.title)}${summary ? ` ${truncate(summary, 60)}` : ""}`;
      continue;
    }
    if (event.kind === "tool_result") {
      const name = event.title.replace(/ 返回$/, "");
      const open = [...steps].reverse().find((step): step is Extract<Step, { kind: "tool" }> => step.kind === "tool" && step.tool.name === name && step.tool.result === undefined);
      if (open) {
        open.tool.result = event.body;
        open.tool.failed = isFailed(event.body);
      }
      continue;
    }
    if (event.kind === "message") {
      const text = event.body.trim();
      // 有的运行时会把任务原文回显成一条消息，提问气泡里已经有了，不再重复
      if (!text || event.agent === "user" || (input && text.startsWith(input.slice(0, 120)))) continue;
      const key = `${prefix}-${event.seq}`;
      if (event.title === "reasoning") {
        // 兼容旧版 OpenHands 事件：推理内容以 message/reasoning 发送
        rememberThought(key, text);
        continue;
      }
      if (event.agent !== "main" && event.agent !== "agent") {
        steps.push({ key, kind: "subagent", text });
      } else {
        steps.push({ key, kind: "message", text });
        answerIndex = steps.length - 1;
      }
      latest = truncate(text.replace(/\s+/g, " "), 60);
      continue;
    }
    if (event.kind === "usage") {
      const data = event.data as { prompt_tokens?: number; completion_tokens?: number; cost_usd?: number };
      usage = {
        prompt: usage.prompt + Number(data.prompt_tokens ?? 0),
        completion: usage.completion + Number(data.completion_tokens ?? 0),
        cost: usage.cost + Number(data.cost_usd ?? 0),
      };
      continue;
    }
    if (event.kind === "error") {
      if (event.title === "traceback") {
        errorDetail = event.body || errorDetail;
      } else {
        errorMessage = event.body || event.title || errorMessage;
        errorDetail = errorDetail || event.body || event.title;
      }
    }
  }

  // 最后一条主智能体消息是回答，更早的主智能体消息归入执行过程；没有消息时用 finish 工具带的结论
  let answer = "";
  if (answerIndex >= 0) {
    const answered = steps.splice(answerIndex, 1)[0] as Extract<Step, { kind: "message" }>;
    answer = answered.text;
  } else if (finishMessage) {
    answer = finishMessage;
  }

  const status = liveStatus ?? run.status;
  const live = !!status && LIVE_STATUSES.has(status);
  const thinking = thoughts.map((item) => item.text).filter((text, index, all) => text && all.indexOf(text) === index);
  if (thinking.length) items.push({ key: `${prefix}-thinking`, type: "thinking", runId: run.id, thoughts: thinking, live });
  if (steps.length) items.push({ key: `${prefix}-process`, type: "process", runId: run.id, steps, latest });
  if (answer) items.push({ key: `${prefix}-answer`, type: "assistant", runId: run.id, text: answer, streaming: live });
  const citationList = Array.from(sources.values());
  if (citationList.length) items.push({ key: `${prefix}-sources`, type: "sources", runId: run.id, sources: citationList });
  for (const entry of asks) items.push({ key: entry.key, type: "ask", runId: run.id, ask: entry.ask, seq: entry.seq });
  if (live) {
    items.push({ key: `${prefix}-typing`, type: "typing", runId: run.id, status });
    return items;
  }

  const pending = approvals.filter((approval) => approval.status === "pending");
  for (const approval of approvals.filter((item) => item.status !== "pending")) {
    items.push({ key: `${prefix}-approval-${approval.id}`, type: "approval", runId: run.id, approval: { ...approval, run_status: run.status } });
  }
  if (status === "waiting_approval") {
    for (const approval of pending) items.push({ key: `${prefix}-approval-${approval.id}`, type: "approval", runId: run.id, approval });
    return items;
  }
  for (const approval of pending) items.push({ key: `${prefix}-approval-${approval.id}`, type: "approval", runId: run.id, approval: { ...approval, run_status: status } });

  const closing = CLOSING[status ?? ""];
  if (closing) {
    const tokens = usage.prompt + usage.completion;
    const tokenText = tokens > 0 ? `本次消耗 ${formatTokens(tokens)} token${usage.cost > 0 ? ` · ${formatMoney(usage.cost)}` : ""}` : "";
    let title = closing.title;
    let desc = "";
    let errorHint: string | undefined;
    let errorDetailText: string | undefined;
    if (status === "error") {
      const explanation = explainError(errorMessage || run.error || errorDetail || "执行过程中出错");
      title = explanation.title;
      desc = explanation.summary;
      errorHint = explanation.hint;
      errorDetailText = explanation.detail !== explanation.summary ? explanation.detail : errorDetail || undefined;
    }
    if (asks.length && run.kind === "chat") {
      title = "等待你的选择";
      desc = "选好后会自动作为新消息继续执行。";
    }
    desc = [desc, tokenText].filter(Boolean).join("；");
    items.push({
      key: `${prefix}-footer`, type: "footer", runId: run.id, tone: closing.tone, title, desc,
      errorDetail: errorDetailText, errorHint, artifacts, answer, run,
    });
  }
  return items;
}

function artifactLabel(artifacts: Artifact[]): string {
  const added = artifacts.filter((artifact) => artifact.change === "added").length;
  const modified = artifacts.filter((artifact) => artifact.change === "modified").length;
  if (!added && !modified) return `生成的文件 ${artifacts.length} 个`;
  return `本次${[added ? `新增 ${added} 个` : "", modified ? `更新 ${modified} 个` : ""].filter(Boolean).join("、")}文件`;
}

function durationOf(run: Run): number | null {
  if (run.started_at && run.finished_at) return (new Date(run.finished_at).getTime() - new Date(run.started_at).getTime()) / 1000;
  return typeof run.meta.duration_s === "number" ? run.meta.duration_s : null;
}

/** 从剪贴板或拖放的 DataTransfer 里取出文件（复制文件、截图都可以） */
function filesOf(transfer: DataTransfer | null): File[] {
  const items = Array.from(transfer?.items ?? []);
  const fromItems = items.filter((item) => item.kind === "file").map((item) => item.getAsFile());
  const files = fromItems.some(Boolean) ? fromItems : Array.from(transfer?.files ?? []);
  return files.filter((file): file is File => !!file);
}

export function ChatPage() {
  const can = useCan();
  const allowed = can("sessions", "create") && can("runs", "create");
  if (!allowed) {
    return <ErrorState title="当前角色不能发起任务" error={new Error("如需使用，请联系管理员把角色调整为「成员」或「审批人」")} />;
  }
  return <Workspace />;
}

function Workspace() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const sessionId = searchParams.get("session");
  const detailOpen = useUiStore((state) => state.detailPanelOpen);
  const detailTab = useUiStore((state) => state.detailTab);
  const setDetailOpen = useUiStore((state) => state.setDetailPanelOpen);
  const setDetailTab = useUiStore((state) => state.setDetailTab);
  const approvalPolicy = useUiStore((state) => state.approvalPolicy);
  const setApprovalPolicy = useUiStore((state) => state.setApprovalPolicy);
  const webSearch = useUiStore((state) => state.webSearch);
  const setWebSearch = useUiStore((state) => state.setWebSearch);
  const planMode = useUiStore((state) => state.planMode);
  const setPlanMode = useUiStore((state) => state.setPlanMode);
  const openSession = useUiStore((state) => state.openSession);
  const sessionQuery = useSession(sessionId);
  const runsQuery = useSessionRuns(sessionId);
  const filesQuery = useSessionFiles(sessionId);
  const sessionArtifacts = useSessionArtifacts(sessionId);
  const catalog = useCatalog();
  const models = useModels();
  const modelId = useModelStore((state) => state.selectedId);
  const setModelId = useModelStore((state) => state.setSelectedId);
  // 选过的模型被停用或删除后，自动回到「跟随默认」
  const effectiveModelId =
    modelId === PLATFORM_MODEL_ID
      ? models.data
        ? PLATFORM_MODEL_ID
        : null
      : models.data?.models.some((item) => item.id === modelId && item.enabled)
        ? modelId
        : null;
  const workspaces = useWorkspaces();
  const actions = useSessionActions();
  const preview = useArtifactPreview();
  const messageMenu = useContextMenu();

  const [input, setInput] = useState("");
  const [presetMode] = useState<"chat" | "task">(() => (searchParams.get("kind") === "task" ? "task" : "chat"));
  const [scenario, setScenario] = useState("main");
  const [workspaceId, setWorkspaceId] = useState<string | null>(null);
  const [renaming, setRenaming] = useState(false);
  const [renameValue, setRenameValue] = useState("");
  const [dragging, setDragging] = useState(false);
  const [atBottom, setAtBottom] = useState(true);
  const [clarify, setClarify] = useState<{ text: string } | null>(null);
  const [stoppingRunId, setStoppingRunId] = useState<string | null>(null);
  const [queue, setQueue] = useState<QueuedMessage[]>([]);
  const [pendingSend, setPendingSend] = useState<QueuedMessage | null>(null);
  const createSession = useCreateSession();
  const createRun = useCreateRun();
  const upload = useUploadFile();
  const removeFile = useDeleteSessionFile();
  const cancelRun = useCancelRun();
  const nextKey = useIdempotencyKey();
  const scrollRef = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const dragDepth = useRef(0);
  const queueSeq = useRef(0);
  const lastTerminalRef = useRef<string | null>(null);

  const session = sessionQuery.data?.session ?? null;
  const runs = useMemo(() => [...(runsQuery.data?.runs ?? [])].reverse(), [runsQuery.data]);
  const latest = runs[runs.length - 1];
  const older = runs.slice(0, -1);
  const live = useRunEvents(latest?.id);
  const liveDetail = useRun(latest?.id);
  const canUpload = useCan()("sessions", "upload");

  useEffect(() => {
    if (session) openSession({ sessionId: session.id, title: session.title, kind: session.kind });
  }, [session?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!workspaces.data?.workspaces.length) return;
    setWorkspaceId((current) => current ?? workspaces.data.workspaces[0].id);
  }, [workspaces.data]);

  const snapshots = useQueries({
    queries: older.map((run) => ({
      queryKey: ["run-history", run.id],
      queryFn: async () => {
        const [events, detail] = await Promise.all([
          request<EventsResponse>(`/v1/runs/${run.id}/events?after=0&limit=2000`),
          request<{ run: Run; artifacts: Artifact[]; approvals: Approval[] }>(`/v1/runs/${run.id}`),
        ]);
        return { events: events.events, artifacts: detail.artifacts, approvals: detail.approvals };
      },
      staleTime: Number.POSITIVE_INFINITY,
    })),
  });

  const liveStatus = live.status ?? latest?.status ?? null;
  const running = !!liveStatus && !["done", "needs_fix", "error", "rejected", "cancelled", "expired"].includes(liveStatus);
  const stopping = !!latest && stoppingRunId === latest.id;

  useEffect(() => {
    if (!running) setStoppingRunId(null);
  }, [running]);
  useEffect(() => {
    setStoppingRunId(null);
    setClarify(null);
    setQueue([]);
    setPendingSend(null);
    lastTerminalRef.current = null;
  }, [sessionId]);

  const items = useMemo<RunItem[]>(() => {
    const result: RunItem[] = [];
    runs.forEach((run, index) => {
      const isLatest = index === runs.length - 1;
      const snapshot = snapshots[index]?.data;
      const events = isLatest ? live.events : snapshot?.events ?? [];
      const approvals = isLatest ? liveDetail.data?.approvals ?? [] : snapshot?.approvals ?? [];
      const artifacts = isLatest ? liveDetail.data?.artifacts ?? [] : snapshot?.artifacts ?? [];
      if (!isLatest && !snapshot) return;
      result.push(...buildRunItems(run, events, approvals, artifacts, isLatest ? liveStatus : run.status));
    });
    return result;
  }, [runs, snapshots, live.events, liveDetail.data, liveStatus]);

  const onScroll = () => {
    const element = scrollRef.current;
    if (!element) return;
    const bottom = element.scrollHeight - element.scrollTop - element.clientHeight < 96;
    stick.current = bottom;
    setAtBottom(bottom);
  };
  const scrollToBottom = () => {
    const element = scrollRef.current;
    if (element) element.scrollTop = element.scrollHeight;
  };
  useLayoutEffect(() => {
    stick.current = true; // 切换会话时回到最新一条
    setAtBottom(true);
    scrollToBottom();
  }, [sessionId]);
  useLayoutEffect(() => {
    if (stick.current) scrollToBottom();
  }, [items.length]);
  useEffect(() => {
    const content = scrollRef.current?.firstElementChild;
    if (!content) return;
    // 内容在首帧之后才长高（产物列表、文件标签异步渲染）：仍贴着底部时跟着滚到底
    const observer = new ResizeObserver(() => {
      if (scrollRef.current && stick.current) scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    });
    observer.observe(content);
    return () => observer.disconnect();
  }, [sessionId]);

  const pendingFiles = (filesQuery.data?.files ?? []).filter((file) => !file.consumed);

  const ensureSession = async (fallbackText: string): Promise<Session> => {
    if (session) return session;
    const created = await createSession.mutateAsync({
      runtime: DEFAULT_RUNTIME,
      kind: presetMode,
      workspace_id: workspaceId ?? undefined,
      title: fallbackText.trim().slice(0, 60) || (presetMode === "chat" ? "新对话" : "新任务"),
    });
    setSearchParams({ session: created.session.id }, { replace: true });
    return created.session;
  };

  const dispatch = async (text: string, overrides?: { planMode?: boolean; webSearch?: boolean }): Promise<boolean> => {
    try {
      const target = await ensureSession(text);
      const effective = target.kind === "chat" ? "chat" : scenario;
      const usePlan = overrides?.planMode ?? planMode;
      const useWeb = overrides?.webSearch ?? webSearch;
      // 只有图片走视觉输入；其他附件仍由运行开始时投递到工作区
      const imageIds = pendingFiles.filter((file) => file.content_type.startsWith("image/")).slice(0, 4).map((file) => file.id);
      const idempotencyKey = nextKey(JSON.stringify({
        session_id: target.id, input: text, scenario: effective, model: effectiveModelId, approval_policy: approvalPolicy,
        images: imageIds, web_search: useWeb, plan_mode: usePlan,
      }));
      await createRun.mutateAsync({
        body: {
          session_id: target.id, input: text, scenario: effective, model_profile_id: effectiveModelId,
          approval_policy: approvalPolicy, images: imageIds, web_search: useWeb, plan_mode: usePlan,
        },
        idempotencyKey,
      });
      setInput("");
      stick.current = true;
      setAtBottom(true);
      return true;
    } catch (error) {
      showApiError(error);
      return false;
    }
  };

  const send = async (textOverride?: string) => {
    const text = (textOverride ?? input).trim();
    if (!text) return;
    if (running) {
      // 运行中发送不打断：先入队，本轮结束后按顺序自动继续
      queueSeq.current += 1;
      setQueue((current) => [...current, { id: `q-${queueSeq.current}`, text }]);
      setInput("");
      stick.current = true;
      feedback.success("已加入队列，本轮结束后自动发送");
      return;
    }
    if (createRun.isPending || createSession.isPending) return;
    if (!textOverride) {
      setClarify(null);
      if (shouldClarify(text, { hasFiles: pendingFiles.length > 0, isFirstRun: !session || runs.length === 0 })) {
        setClarify({ text });
        return;
      }
    }
    await dispatch(text);
  };

  // 本轮正常结束或被取消后，自动继续队列里的下一条；同一轮只续跑一次，失败时把消息放回队列
  useEffect(() => {
    if (running || pendingSend || !queue.length) return;
    if (liveStatus !== "done" && liveStatus !== "cancelled") return;
    const terminalKey = `${latest?.id ?? "none"}:${liveStatus}`;
    if (lastTerminalRef.current === terminalKey) return;
    lastTerminalRef.current = terminalKey;
    const next = queue[0];
    setQueue((current) => current.slice(1));
    void dispatch(next.text).then((ok) => {
      if (!ok) setQueue((current) => [next, ...current]);
    });
  }, [running, queue, pendingSend, liveStatus, latest?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  // 「立即发送」：先停掉当前任务，等它真正结束后再发出
  useEffect(() => {
    if (running || !pendingSend) return;
    const item = pendingSend;
    setPendingSend(null);
    void dispatch(item.text).then((ok) => {
      if (!ok) setQueue((current) => [item, ...current]);
    });
  }, [running, pendingSend]); // eslint-disable-line react-hooks/exhaustive-deps

  const editQueued = (item: QueuedMessage) => {
    setQueue((current) => current.filter((entry) => entry.id !== item.id));
    setInput(item.text);
    document.querySelector<HTMLTextAreaElement>(".composer textarea")?.focus();
  };

  const removeQueued = (item: QueuedMessage) => setQueue((current) => current.filter((entry) => entry.id !== item.id));

  const sendQueuedNow = (item: QueuedMessage) => {
    setQueue((current) => current.filter((entry) => entry.id !== item.id));
    setPendingSend(item);
    if (running) onStop();
  };

  const executePlan = (plan: string) => {
    if (!plan.trim()) return;
    void dispatch(`请按以下已确认的计划执行，完成后给出结果与产出文件：\n\n${plan}`, { planMode: false });
  };

  const submitClarify = async (extra: string) => {
    const original = clarify?.text ?? input.trim();
    setClarify(null);
    const combined = extra ? `${original}\n\n【补充说明】\n${extra}` : original;
    if (combined) await dispatch(combined);
  };

  const skipClarify = async () => {
    const original = clarify?.text ?? input.trim();
    setClarify(null);
    if (original) await dispatch(original);
  };

  // 导入文件：选择、拖放、粘贴都走这里。文件在下一轮运行开始时导入工作区，发出前可以移除
  const uploadFiles = async (files: File[]) => {
    const accepted = files.filter((file) => {
      if (file.size <= MAX_UPLOAD_BYTES) return true;
      feedback.error(`${file.name} 超过 512MB 上限`);
      return false;
    });
    if (!accepted.length) return;
    try {
      const target = await ensureSession(input);
      for (const file of accepted) await upload.mutateAsync({ sessionId: target.id, file });
      feedback.success(accepted.length === 1 ? `已添加 ${accepted[0].name}，下一轮对话时导入` : `已添加 ${accepted.length} 个文件，下一轮对话时导入`);
      stick.current = true;
    } catch (error) {
      showApiError(error);
    }
  };

  const onRemoveFile = (file: SessionFile) =>
    session && removeFile.mutate({ sessionId: session.id, fileId: file.id }, { onSuccess: () => feedback.success(`已移除 ${file.filename}`), onError: showApiError });

  const archived = !!session?.archived_at;
  const dropAllowed = canUpload && !archived && !createSession.isPending;
  const hasFiles = (event: DragEvent<HTMLElement>) => Array.from(event.dataTransfer?.types ?? []).includes("Files");
  const onDragEnter = (event: DragEvent<HTMLElement>) => {
    if (!dropAllowed || !hasFiles(event)) return;
    event.preventDefault();
    dragDepth.current += 1;
    setDragging(true);
  };
  const onDragOver = (event: DragEvent<HTMLElement>) => {
    if (!dropAllowed || !hasFiles(event)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
  };
  const onDragLeave = () => {
    if (dragDepth.current <= 0) return;
    dragDepth.current -= 1;
    if (dragDepth.current === 0) setDragging(false);
  };
  const onDrop = (event: DragEvent<HTMLElement>) => {
    if (!dropAllowed || !hasFiles(event)) return;
    event.preventDefault();
    dragDepth.current = 0;
    setDragging(false);
    void uploadFiles(filesOf(event.dataTransfer));
  };

  const onStop = () => {
    if (!latest || stopping) return;
    setStoppingRunId(latest.id);
    cancelRun.mutate(
      { runId: latest.id },
      {
        onSuccess: (data) => {
          if (data.run.status === "cancelled") {
            setStoppingRunId(null);
            feedback.success("已停止");
          } else {
            feedback.success("正在停止…");
          }
        },
        onError: (error) => {
          setStoppingRunId(null);
          showApiError(error);
        },
      },
    );
  };

  const mode = session ? session.kind : presetMode;
  const sending = createRun.isPending || createSession.isPending;
  const currentStatus = liveStatus ?? session?.last_status;
  const fileCount = sessionArtifacts.data?.total ?? 0;

  const openDetail = (tab: string) => {
    setDetailTab(tab);
    setDetailOpen(true);
  };

  const onMessageMenu = (event: ReactMouseEvent, text: string, runId: string) => {
    messageMenu.open(event, [
      { key: "copy", label: "复制内容", icon: <CopyOutlined />, onClick: () => void copyText(text).then((ok) => (ok ? feedback.success("已复制") : feedback.error("复制失败"))) },
      { key: "copy-md", label: "复制为 Markdown", icon: <FileTextOutlined />, onClick: () => void copyText(text).then((ok) => (ok ? feedback.success("已复制") : feedback.error("复制失败"))) },
      divider(),
      { key: "open-run", label: "在独立页面查看这次运行", icon: <ExportOutlined />, onClick: () => navigate(`/runs/${runId}`) },
    ]);
  };

  const commitRename = async () => {
    const title = renameValue.trim();
    setRenaming(false);
    if (session && title && title !== session.title) await actions.rename(session, title);
  };

  if (sessionId && sessionQuery.isLoading) return <PageLoading />;
  if (sessionId && !session) {
    const notFound = sessionQuery.error instanceof ApiError && sessionQuery.error.status === 404;
    return (
      <div className="page-body">
        <ErrorState
          title="无法打开这个会话"
          error={sessionQuery.error instanceof Error && !notFound ? sessionQuery.error : new Error("会话不存在，或不属于当前账号")}
          onRetry={() => navigate("/chat", { replace: true })}
        />
      </div>
    );
  }

  const composerProps = {
    value: input,
    onChange: setInput,
    onSend: () => void send(),
    busy: sending || archived,
    stopping,
    approvalPolicy,
    onApprovalPolicyChange: setApprovalPolicy,
    webSearch,
    onWebSearchChange: setWebSearch,
    planMode,
    onPlanModeChange: setPlanMode,
    queuedCount: queue.length,
    pendingSend: !!pendingSend,
    catalog: catalog.data,
    models: models.data,
    modelId: effectiveModelId,
    onModelChange: setModelId,
    files: pendingFiles,
    onUpload: (file: File) => void uploadFiles([file]),
    uploading: upload.isPending,
    canUpload: dropAllowed,
    onRemoveFile,
  };

  return (
    <div
      className={`chat-dropzone ${dragging ? "is-dragging" : ""}`}
      style={{ display: "flex", flex: 1, minHeight: 0, minWidth: 0 }}
      onDragEnter={onDragEnter}
      onDragOver={onDragOver}
      onDragLeave={onDragLeave}
      onDrop={onDrop}
    >
      <div className="chat-workspace">
        {session ? (
          <header className="chat-header">
            <span className="session-item-icon">{session.kind === "chat" ? <MessageOutlined /> : <CodeOutlined />}</span>
            {renaming ? (
              <Input
                autoFocus
                size="small"
                value={renameValue}
                maxLength={300}
                style={{ width: 280 }}
                onChange={(event) => setRenameValue(event.target.value)}
                onPressEnter={() => void commitRename()}
                onBlur={() => void commitRename()}
                aria-label="会话标题"
              />
            ) : (
              <Tooltip title="点击重命名">
                <span
                  className="chat-header-title truncate"
                  onClick={() => {
                    setRenameValue(session.title);
                    setRenaming(true);
                  }}
                >
                  {session.title}
                </span>
              </Tooltip>
            )}
            <Tooltip title={statusHint(currentStatus)}>
              <span>
                <RunStatusTag status={currentStatus} />
              </span>
            </Tooltip>
            <span style={{ flex: 1 }} />
            <Tooltip title="这次会话里现存的文件">
              <Button
                type="text"
                size="small"
                className={detailOpen && detailTab === "files" ? "is-active" : ""}
                icon={<FolderOpenOutlined />}
                onClick={() => openDetail("files")}
                aria-label="会话文件"
              >
                文件{fileCount > 0 ? ` ${fileCount}` : ""}
              </Button>
            </Tooltip>
            <Tooltip title={detailOpen ? "收起详情面板" : "查看执行记录与详情"}>
              <Button type="text" size="small" className={detailOpen ? "is-active" : ""} icon={<ProfileOutlined />} onClick={() => openDetail("events")} aria-pressed={detailOpen} aria-label="详情面板" />
            </Tooltip>
            <Dropdown
              trigger={["click"]}
              menu={{
                items: [
                  { key: "rename", icon: <EditOutlined />, label: "重命名", onClick: () => { setRenameValue(session.title); setRenaming(true); } },
                  { key: "pin", icon: <PushpinOutlined />, label: session.pinned_at ? "取消置顶" : "置顶", onClick: () => void actions.togglePin(session) },
                  { key: "archive", icon: archived ? <UndoOutlined /> : <InboxOutlined />, label: archived ? "取消归档" : "归档", onClick: () => void actions.toggleArchive(session) },
                  { type: "divider" },
                  { key: "copy", icon: <CopyOutlined />, label: "复制会话 ID", onClick: () => actions.copyId(session) },
                  { key: "delete", icon: <CloseOutlined />, label: "删除会话", danger: true, onClick: () => { actions.remove(session); } },
                ],
              }}
            >
              <Button type="text" size="small" icon={<MoreOutlined />} aria-label="更多操作" />
            </Dropdown>
          </header>
        ) : null}

        {session ? (
          <>
            <div className="chat-scroll-wrap">
              <div ref={scrollRef} className="chat-scroll" onScroll={onScroll}>
                <div className="chat-scroll-inner">
                  {archived && (
                    <div className="notice-card is-warning">
                      <UndoOutlined style={{ color: "var(--warning)" }} />
                      <div className="notice-card-body">
                        <div className="notice-card-title">这个会话已归档</div>
                      </div>
                      <Button size="small" onClick={() => void actions.toggleArchive(session)}>
                        取消归档
                      </Button>
                    </div>
                  )}
                  {items.length === 0 && <EmptyConversation kind={session.kind} />}
                  {items.map((item) => {
                    switch (item.type) {
                      case "user":
                        return (
                          <div key={item.key} className="msg-row is-user">
                            <div className="msg-body">
                              <div className="msg-bubble-user">{item.text}</div>
                            </div>
                            <div className="msg-avatar is-user">
                              <UserOutlined />
                            </div>
                          </div>
                        );
                      case "thinking":
                        return <ThinkingBlock key={item.key} thoughts={item.thoughts} live={item.live} />;
                      case "process":
                        return <ProcessBlock key={item.key} steps={item.steps} latest={item.latest} live={running} />;
                      case "assistant":
                        return (
                          <div key={item.key} className="msg-row" onContextMenu={(event) => onMessageMenu(event, item.text, item.runId)}>
                            <div className="msg-avatar is-agent">
                              <RobotOutlined />
                            </div>
                            <div className="msg-body">
                              <Markdown>{item.text}</Markdown>
                              <div className="msg-meta">
                                {item.streaming && (
                                  <span>
                                    <LoadingOutlined /> 仍在继续
                                  </span>
                                )}
                                <span className="msg-actions">
                                  <Tooltip title="复制">
                                    <Button type="text" size="small" icon={<CopyOutlined />} onClick={() => void copyText(item.text).then((ok) => ok && feedback.success("已复制"))} />
                                  </Tooltip>
                                  <Tooltip title="查看这次运行">
                                    <Button type="text" size="small" icon={<ExportOutlined />} onClick={() => navigate(`/runs/${item.runId}`)} />
                                  </Tooltip>
                                </span>
                              </div>
                            </div>
                          </div>
                        );
                      case "sources":
                        return <SourceList key={item.key} sources={item.sources} />;
                      case "ask": {
                        const askRun = runs.findIndex((run) => run.id === item.runId);
                        const askRunKind = askRun >= 0 ? runs[askRun].kind : null;
                        const answered = askRun >= 0
                          ? runs.slice(askRun + 1).find((run) => run.input.includes(`关于「${item.ask.question}」`))?.input ?? null
                          : null;
                        return (
                          <AskCard
                            key={item.key}
                            ask={item.ask}
                            active={askRunKind === "chat" && latest?.id === item.runId && !running}
                            submittedAnswer={answered}
                            busy={running || createRun.isPending}
                            onSubmit={(answer) => void dispatch(answer)}
                          />
                        );
                      }
                      case "approval":
                        return (
                          <div key={item.key} className="msg-row">
                            <div className="msg-avatar is-agent" style={{ background: "var(--warning-soft)", color: "var(--warning)" }}>
                              <ThunderboltOutlined />
                            </div>
                            <div className="msg-body" style={{ maxWidth: "100%", flex: 1 }}>
                              <ApprovalCard approval={item.approval} onDecided={() => void runsQuery.refetch()} />
                            </div>
                          </div>
                        );
                      case "typing":
                        return (
                          <div key={item.key} className="msg-row">
                            <div className="msg-avatar is-agent">
                              <RobotOutlined />
                            </div>
                            <div className="typing-row">
                              <span className="typing-dots" aria-hidden>
                                <i />
                                <i />
                                <i />
                              </span>
                              {item.status === "queued" ? "已提交，等待开始执行…" : item.status === "paused" ? "已暂停" : stopping ? "正在停止…" : "正在执行，阶段进展与工具调用会实时显示"}
                            </div>
                          </div>
                        );
                      case "footer":
                        return (
                          <RunFooter
                            key={item.key}
                            item={item}
                            onPreview={(artifact) => void preview.open(artifact)}
                            onOpenRun={() => navigate(`/runs/${item.runId}`)}
                            onExecutePlan={() => executePlan(item.answer)}
                          />
                        );
                    }
                  })}
                </div>
              </div>
              {!atBottom && (
                <button type="button" className="jump-latest" onClick={() => { stick.current = true; setAtBottom(true); scrollToBottom(); }}>
                  <ArrowDownOutlined /> 回到最新
                </button>
              )}
            </div>
            {clarify && (
              <ClarifyCard
                original={clarify.text}
                busy={createRun.isPending || createSession.isPending}
                onSubmit={(extra) => void submitClarify(extra)}
                onSkip={() => void skipClarify()}
                onCancel={() => setClarify(null)}
              />
            )}
            {queue.length > 0 && (
              <div className="queue-panel">
                <div className="queue-panel-head">
                  <ClockCircleOutlined />
                  <span>待发送 {queue.length} 条</span>
                  <span className="text-tertiary">{pendingSend ? "正在停止当前任务，随后发送…" : "本轮结束后自动按顺序继续"}</span>
                </div>
                {queue.map((item, index) => (
                  <div className="queue-item" key={item.id}>
                    <span className="queue-index">{index + 1}</span>
                    <span className="queue-text" title={item.text}>{item.text}</span>
                    <span className="queue-actions">
                      <Tooltip title="编辑后重新发送">
                        <Button type="text" size="small" icon={<EditOutlined />} onClick={() => editQueued(item)} aria-label="编辑队列消息" />
                      </Tooltip>
                      <Tooltip title="停止当前任务，立即发送这条">
                        <Button type="text" size="small" icon={<ThunderboltOutlined />} onClick={() => sendQueuedNow(item)} aria-label="立即发送" />
                      </Tooltip>
                      <Tooltip title="移出队列">
                        <Button type="text" size="small" icon={<CloseOutlined />} onClick={() => removeQueued(item)} aria-label="移出队列" />
                      </Tooltip>
                    </span>
                  </div>
                ))}
              </div>
            )}
            <Composer
              {...composerProps}
              onStop={running ? onStop : undefined}
              running={running}
              session={session}
              mode={mode}
              scenario={scenario}
              onScenarioChange={setScenario}
              placeholder={archived ? "会话已归档，恢复后才能继续" : undefined}
            />
          </>
        ) : (
          <Welcome
            mode={presetMode}
            catalog={catalog.data}
            onPick={(text) => {
              setInput(text);
              document.querySelector<HTMLTextAreaElement>(".composer textarea")?.focus();
            }}
            preComposer={
              clarify ? (
                <ClarifyCard
                  original={clarify.text}
                  busy={createRun.isPending || createSession.isPending}
                  onSubmit={(extra) => void submitClarify(extra)}
                  onSkip={() => void skipClarify()}
                  onCancel={() => setClarify(null)}
                />
              ) : null
            }
            composer={
              <Composer
                {...composerProps}
                running={false}
                session={null}
                mode={presetMode}
                scenario={scenario}
                onScenarioChange={setScenario}
              />
            }
          />
        )}
      </div>
      {dragging && (
        <div className="drop-overlay">
          <div className="drop-overlay-card">
            <InboxOutlined />
            <div className="drop-overlay-title">松开鼠标，导入文件</div>
          </div>
        </div>
      )}
      {detailOpen && session && (
        <DetailPanel
          sessionId={session.id}
          runId={latest?.id ?? null}
          events={latest ? live.events : []}
          connection={latest ? live.connection : "idle"}
          liveStatus={liveStatus}
          onClose={() => setDetailOpen(false)}
          onPreview={(artifact) => void preview.open(artifact)}
        />
      )}
      {preview.element}
      {messageMenu.element}
    </div>
  );
}

/** 执行过程里的阶段反馈：与工具调用按时间穿插，单条可展开查看全文 */
function StageStepRow({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  return (
    <div>
      <div className="stage-row" onClick={() => setOpen(!open)} role="button" tabIndex={0} aria-expanded={open}>
        <span className="stage-chip">阶段</span>
        <span className="stage-row-text">{truncate(text.replace(/\s+/g, " "), 160)}</span>
      </div>
      {open && (
        <div className="tool-row-detail" onClick={(event) => event.stopPropagation()}>
          <div className="md-body" style={{ fontSize: 13 }}>
            <Markdown>{text}</Markdown>
          </div>
        </div>
      )}
    </div>
  );
}

function sourceDomain(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}

/** 结论后的参考来源：按 URL 去重，标注来源站点，链接可直接打开 */
function SourceList({ sources }: { sources: Source[] }) {
  return (
    <div className="msg-row is-sources">
      <div className="msg-avatar is-sources">
        <GlobalOutlined />
      </div>
      <div className="msg-body" style={{ flex: 1, maxWidth: "100%" }}>
        <div className="sources-card">
          <div className="sources-head">
            <GlobalOutlined />
            <span>参考 {sources.length} 篇资料</span>
          </div>
          <ol className="sources-list">
            {sources.map((item) => (
              <li key={item.url}>
                <a href={item.url} target="_blank" rel="noreferrer noopener">
                  {item.title || item.url}
                </a>
                <span className="sources-domain">{item.source || sourceDomain(item.url)}</span>
                {item.snippet && <div className="sources-snippet">{item.snippet}</div>}
              </li>
            ))}
          </ol>
        </div>
      </div>
    </div>
  );
}

/** 执行过程：默认折叠，运行中只显示摘要与最新一步；阶段反馈与工具调用按发生顺序穿插 */
function ProcessBlock({ steps, latest, live }: { steps: Step[]; latest: string; live: boolean }) {
  const [open, setOpen] = useState(false);
  const tools = steps.filter((step) => step.kind === "tool");
  const failed = tools.filter((step) => step.tool.failed).length;
  const stageCount = steps.filter((step) => step.kind === "stage").length;
  const noteCount = steps.filter((step) => step.kind === "note" || step.kind === "message").length;
  const subagentCount = steps.filter((step) => step.kind === "subagent").length;
  const summary = [
    tools.length ? `${tools.length} 个工具` : "",
    stageCount ? `${stageCount} 条阶段` : "",
    noteCount ? `${noteCount} 条说明` : "",
    subagentCount ? `${subagentCount} 个子任务` : "",
  ].filter(Boolean).join(" · ");
  const toggle = () => {
    setOpen(!open);
  };
  return (
    <div className="msg-row">
      <div className="msg-avatar is-process">
        <ToolOutlined />
      </div>
      <div className="msg-body" style={{ flex: 1, maxWidth: "100%" }}>
        <div className="process-block">
          <div className="process-head" onClick={toggle} role="button" tabIndex={0} aria-expanded={open} onKeyDown={(event) => (event.key === "Enter" || event.key === " ") && toggle()}>
            {live ? <LoadingOutlined className="process-live" /> : open ? <DownOutlined /> : <RightOutlined />}
            <span className="process-title">{live ? "正在执行" : "执行过程"}</span>
            <span className="process-summary">{summary}</span>
            {failed > 0 && <span style={{ color: "var(--error)" }}>{failed} 个失败</span>}
            {live && latest && <span className="process-latest truncate">{latest}</span>}
          </div>
          {open && (
            <div className="process-body">
              {steps.map((step) => {
                if (step.kind === "tool") return <ToolRow key={step.key} tool={step.tool} />;
                if (step.kind === "stage") return <StageStepRow key={step.key} text={step.text} />;
                return <NoteRow key={step.key} text={step.text} subagent={step.kind === "subagent"} />;
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function ToolRow({ tool }: { tool: ToolEntry }) {
  const [open, setOpen] = useState(false);
  const summary = useMemo(() => toolSummary(parseArgs(tool.args)) || tool.args, [tool.args]);
  return (
    <div>
      <div className="tool-row" onClick={() => setOpen(!open)} role="button" tabIndex={0} aria-expanded={open} title={summary}>
        {tool.result === undefined ? <LoadingOutlined style={{ color: "var(--accent)" }} /> : tool.failed ? <CloseCircleFilled style={{ color: "var(--error)" }} /> : <CheckCircleFilled style={{ color: "var(--success)" }} />}
        <span className="tool-row-name">{toolLabel(tool.name)}</span>
        <span className="tool-row-args">{truncate(summary, 160)}</span>
        {tool.result === undefined && (
          <span className="text-tertiary" style={{ fontSize: 11, flexShrink: 0 }}>
            执行中
          </span>
        )}
      </div>
      {open && (
        <div className="tool-row-detail" onClick={(event) => event.stopPropagation()}>
          <div className="text-tertiary" style={{ fontSize: 11, marginBottom: 4 }}>参数</div>
          <pre className="mono" style={{ margin: "0 0 8px", whiteSpace: "pre-wrap", wordBreak: "break-word" }}>{tool.args}</pre>
          {tool.result !== undefined && (
            <>
              <div className="text-tertiary" style={{ fontSize: 11, marginBottom: 4 }}>返回</div>
              <pre className="mono" style={{ margin: 0, whiteSpace: "pre-wrap", wordBreak: "break-word", color: tool.failed ? "var(--error)" : undefined }}>{tool.result}</pre>
            </>
          )}
        </div>
      )}
    </div>
  );
}

function NoteRow({ text, subagent }: { text: string; subagent: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <div>
      <div className={`note-row ${subagent ? "is-subagent" : ""}`} onClick={() => setOpen(!open)} role="button" tabIndex={0} aria-expanded={open}>
        {subagent ? (
          <span className="chip" style={{ color: "var(--purple)", background: "var(--purple-soft)" }}>
            子任务
          </span>
        ) : (
          <CommentOutlined style={{ color: "var(--text-3)" }} />
        )}
        <span className="note-row-text">{truncate(text.replace(/\s+/g, " "), 160)}</span>
      </div>
      {open && (
        <div className="tool-row-detail" onClick={(event) => event.stopPropagation()}>
          <div className="md-body" style={{ fontSize: 13 }}>
            <Markdown>{text}</Markdown>
          </div>
        </div>
      )}
    </div>
  );
}

/** 一次运行的结尾：结果、耗时与这一轮新增或更新的文件 */
function RunFooter({ item, onPreview, onOpenRun, onExecutePlan }: {
  item: Extract<RunItem, { type: "footer" }>;
  onPreview: (artifact: Artifact) => void;
  onOpenRun: () => void;
  onExecutePlan: () => void;
}) {
  const { run, tone, title, desc, errorDetail, errorHint, artifacts } = item;
  // 只把最终交付的文档类产物摆出来；脚本、图片、压缩包等中间文件收进「全部文件」
  const deliverables = artifacts.filter(isDeliverableArtifact);
  const visible = deliverables.slice(0, 6);
  const intermediates = artifacts.length - deliverables.length;
  const planDone = run.meta?.plan_mode === true && tone === "success";
  return (
    <div className={`run-footer is-${tone}`}>
      <div className="run-footer-line">
        <span className="run-footer-title">{title}</span>
        <span className="run-footer-meta">
          耗时 {formatDurationSeconds(durationOf(run))} · {run.tool_calls} 次工具调用
        </span>
        <Button size="small" type="text" icon={<ExportOutlined />} onClick={onOpenRun}>
          详情
        </Button>
      </div>
      {desc && <div className={`run-footer-desc ${tone === "error" ? "is-error" : ""}`}>{desc}</div>}
      {errorHint && <div className="error-hint">{errorHint}</div>}
      {errorDetail && (
        <details className="error-details">
          <summary>查看技术详情</summary>
          <pre className="mono">{errorDetail}</pre>
        </details>
      )}
      {planDone && (
        <div className="plan-execute">
          <span>计划已就绪，可以先改，也可以直接执行。</span>
          <Button size="small" type="primary" icon={<ThunderboltOutlined />} onClick={onExecutePlan}>
            按此计划执行
          </Button>
        </div>
      )}
      {artifacts.length > 0 && (
        <div className="artifact-chips">
          <span className="artifact-chips-label">{artifactLabel(artifacts)}</span>
          {visible.map((artifact) => (
            <button key={artifact.id} type="button" className="artifact-chip" onClick={() => onPreview(artifact)} title={`${artifact.name} · ${formatBytes(artifact.size)}`}>
              {artifact.change === "modified" ? <EditOutlined /> : <FileDoneOutlined />}
              {artifact.name}
              <span className="text-tertiary">{formatBytes(artifact.size)}</span>
            </button>
          ))}
          {deliverables.length > 6 && (
            <button type="button" className="artifact-chip" onClick={onOpenRun}>
              还有 {deliverables.length - 6} 个交付文档
            </button>
          )}
          {intermediates > 0 && (
            <button type="button" className="artifact-chip is-muted" onClick={onOpenRun} title="查看脚本、图片、压缩包等中间文件">
              <FolderOpenOutlined />
              全部 {artifacts.length} 个文件
            </button>
          )}
        </div>
      )}
    </div>
  );
}

function Welcome({ mode, catalog, onPick, preComposer, composer }: { mode: "chat" | "task"; catalog: Parameters<typeof Composer>[0]["catalog"]; onPick: (text: string) => void; preComposer?: ReactNode; composer: ReactNode }) {
  const suggestions = mode === "task" && catalog
    ? catalog.scenarios
        .slice(0, 6)
        .map((item, index) => ({
          icon: [<TableOutlined />, <FileTextOutlined />, <CodeOutlined />, <ApartmentOutlined />, <ToolOutlined />, <SaveOutlined />][index % 6],
          title: item.title,
          desc: item.prompt ?? item.seed ?? "",
          prompt: item.prompt ?? `${item.title}：请按场景要求完成`,
        }))
    : [];
  return (
    <div className="welcome">
      <div className="welcome-scroll">
        <div className="welcome-inner">
          <div className="welcome-hero">
            <div className="welcome-mark brand-gradient">
              <BrandMark size={34} />
            </div>
            <h1>
              今天要完成什么？<span>说清楚目标就能开始</span>
            </h1>
          </div>
          {suggestions.length > 0 && (
            <div className="suggestion-grid">
              {suggestions.map((item, index) => (
                <button key={item.title} type="button" className="suggestion-card" style={{ animationDelay: `${index * 40}ms` }} onClick={() => onPick(item.prompt)}>
                  <span className="suggestion-icon">{item.icon}</span>
                  <span style={{ minWidth: 0 }}>
                    <div className="suggestion-title">{item.title}</div>
                    <div className="suggestion-desc">{item.desc}</div>
                  </span>
                </button>
              ))}
            </div>
          )}
          {preComposer}
        </div>
      </div>
      {composer}
    </div>
  );
}

function EmptyConversation({ kind }: { kind: string }) {
  return (
    <div className="empty-state">
      <div className="empty-state-icon">{kind === "chat" ? <MessageOutlined /> : <CodeOutlined />}</div>
      <div className="empty-state-title">这个会话还没有运行记录</div>
    </div>
  );
}
