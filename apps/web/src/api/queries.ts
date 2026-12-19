import { useInfiniteQuery, useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { ApiError, request } from "./client";
import type {
  AddMemberResponse,
  AdminStatus,
  Approval,
  ArchivedFilter,
  ApprovalStatus,
  ApprovalsResponse,
  AuditResponse,
  Automation,
  AutomationBody,
  BatchSessionsResponse,
  BudgetResponse,
  Budget,
  CatalogResponse,
  CreateRunBody,
  CreateRunResponse,
  CreateSessionBody,
  CreateSessionResponse,
  DecideApprovalResponse,
  Decision,
  DigestResponse,
  EditedAction,
  HarnessCheckpointResponse,
  HarnessCheckpointsResponse,
  HarnessDiff,
  HarnessRestoreResponse,
  HarnessStatus,
  MemberResponse,
  MembersResponse,
  ModelProfile,
  ModelProfileBody,
  ModelsResponse,
  ModelTestResult,
  Overview,
  PatchSessionBody,
  ReadyzResponse,
  Run,
  RunDetailResponse,
  RunResponse,
  Scope,
  SessionArtifactsResponse,
  SessionFilesResponse,
  SessionResponse,
  DeleteFileResponse,
  SessionRunsResponse,
  SessionsResponse,
  Skill,
  ToolCallsResponse,
  UploadFileResponse,
  UsageResponse,
  UserStateResponse,
  WorkspaceContext,
  WorkspacesResponse,
} from "./types";

const AUDIT_PAGE = 50;

export function useCatalog() {
  return useQuery({
    queryKey: ["catalog"],
    queryFn: () => request<CatalogResponse>("/v1/catalog"),
    staleTime: 60_000,
  });
}

export function useWorkspaces() {
  return useQuery({
    queryKey: ["workspaces"],
    queryFn: () => request<WorkspacesResponse>("/v1/workspaces"),
    staleTime: 60_000,
  });
}

export interface SessionFilters {
  kind: "task" | "chat" | null;
  workspaceId: string | null;
  search: string;
  archived: ArchivedFilter;
  /** me 只看自己的会话；all 看全部成员的（仅管理员） */
  scope: Scope;
  limit: number;
  offset: number;
}

export const DEFAULT_SESSION_FILTERS: SessionFilters = {
  kind: null,
  workspaceId: null,
  search: "",
  archived: "false",
  scope: "me",
  limit: 100,
  offset: 0,
};

// 标题关键字搜索（q）由控制面完成，分页信息准确；置顶会话排在最前
export function useSessions(filters: Partial<SessionFilters> = {}, enabled = true) {
  const { kind, workspaceId, search, archived, scope, limit, offset } = { ...DEFAULT_SESSION_FILTERS, ...filters };
  const keyword = search.trim();
  return useQuery({
    queryKey: ["sessions", kind, workspaceId, keyword, archived, scope, limit, offset],
    queryFn: () => {
      const params = new URLSearchParams({ limit: String(limit), offset: String(offset), archived, scope });
      if (kind) params.set("kind", kind);
      if (workspaceId) params.set("workspace_id", workspaceId);
      if (keyword) params.set("q", keyword);
      return request<SessionsResponse>(`/v1/sessions?${params.toString()}`);
    },
    enabled,
    refetchInterval: 20_000,
    // 切换筛选条件时沿用上一次结果，避免列表闪空或抖动
    placeholderData: (previousData) => previousData,
  });
}

function invalidateSessions(queryClient: QueryClient) {
  queryClient.invalidateQueries({ queryKey: ["sessions"] });
  queryClient.invalidateQueries({ queryKey: ["session"] });
  queryClient.invalidateQueries({ queryKey: ["approvals"] });
}

export function usePatchSession() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ sessionId, body }: { sessionId: string; body: PatchSessionBody }) =>
      request<SessionResponse>(`/v1/sessions/${sessionId}`, { method: "PATCH", body }),
    onSuccess: () => invalidateSessions(queryClient),
  });
}

export function useDeleteSession() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (sessionId: string) =>
      request<{ deleted: boolean; cancelled_runs?: number }>(`/v1/sessions/${sessionId}`, { method: "DELETE" }),
    onSuccess: () => invalidateSessions(queryClient),
  });
}

export function useBatchSessions() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ action, ids }: { action: "archive" | "unarchive" | "delete"; ids: string[] }) =>
      request<BatchSessionsResponse>("/v1/sessions/batch", { method: "POST", body: { action, ids } }),
    onSuccess: () => invalidateSessions(queryClient),
  });
}

export function useWorkspaceContext(workspaceId: string | null | undefined, enabled = true, full = false) {
  return useQuery({
    queryKey: ["workspace-context", workspaceId, full],
    queryFn: () => request<{ workspace: WorkspaceContext }>(`/v1/workspaces/${workspaceId}/context${full ? "?full=true" : ""}`),
    enabled: !!workspaceId && enabled,
  });
}

export function useSaveWorkspaceContext() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ workspaceId, body }: { workspaceId: string; body: { instructions?: string; skills?: Skill[] } }) =>
      request<{ workspace: WorkspaceContext }>(`/v1/workspaces/${workspaceId}/context`, { method: "PUT", body }),
    onSuccess: (_data, variables) => queryClient.invalidateQueries({ queryKey: ["workspace-context", variables.workspaceId] }),
  });
}

export function useWorkspaceContextFull(workspaceId: string | null | undefined) {
  return useWorkspaceContext(workspaceId, !!workspaceId, true);
}

export function useOverview(days = 30, scope: Scope = "me", enabled = true) {
  return useQuery({
    queryKey: ["overview", days, scope],
    queryFn: () => request<Overview>(`/v1/overview?days=${days}&scope=${scope}`),
    enabled,
    refetchInterval: 20_000,
  });
}

export function useSessionArtifacts(sessionId: string | null | undefined, enabled = true) {
  return useQuery({
    queryKey: ["session-artifacts", sessionId],
    queryFn: () => request<SessionArtifactsResponse>(`/v1/sessions/${sessionId}/artifacts`),
    enabled: !!sessionId && enabled,
  });
}

export function useDeleteSessionFile() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ sessionId, fileId }: { sessionId: string; fileId: string }) =>
      request<DeleteFileResponse>(`/v1/sessions/${sessionId}/files/${fileId}`, { method: "DELETE" }),
    onSuccess: (_data, variables) => queryClient.invalidateQueries({ queryKey: ["session-files", variables.sessionId] }),
  });
}

export function useSession(sessionId: string | null | undefined) {
  return useQuery({
    queryKey: ["session", sessionId],
    queryFn: () => request<SessionResponse>(`/v1/sessions/${sessionId}`),
    enabled: !!sessionId,
  });
}

export function useSessionRuns(sessionId: string | null | undefined) {
  return useQuery({
    queryKey: ["session-runs", sessionId],
    queryFn: () => request<SessionRunsResponse>(`/v1/sessions/${sessionId}/runs?limit=200`),
    enabled: !!sessionId,
  });
}

export function useSessionFiles(sessionId: string | null | undefined) {
  return useQuery({
    queryKey: ["session-files", sessionId],
    queryFn: () => request<SessionFilesResponse>(`/v1/sessions/${sessionId}/files`),
    enabled: !!sessionId,
  });
}

export function useRun(runId: string | undefined) {
  return useQuery({
    queryKey: ["run", runId],
    queryFn: () => request<RunDetailResponse>(`/v1/runs/${runId}`),
    enabled: !!runId,
  });
}

export function useRunDigest(runId: string | undefined) {
  return useQuery({
    queryKey: ["run-digest", runId],
    queryFn: () => request<DigestResponse>(`/v1/runs/${runId}/digest`),
    enabled: !!runId,
  });
}

/** 不指定运行时列出调用记录：默认只看自己的，管理员可以看全部成员的 */
export function useToolCalls(runId: string | null, scope: Scope = "me", enabled = true) {
  return useQuery({
    queryKey: ["tool-calls", runId ?? "all", runId ? null : scope],
    queryFn: () =>
      request<ToolCallsResponse>(`/v1/tool-calls?limit=200&scope=${scope}${runId ? `&run_id=${encodeURIComponent(runId)}` : ""}`),
    enabled,
  });
}

export interface ApprovalFilters {
  status: ApprovalStatus | null;
  page: number;
  pageSize: number;
}

export function useApprovals({ status, page, pageSize }: ApprovalFilters, enabled = true) {
  return useQuery({
    queryKey: ["approvals", status, page, pageSize],
    queryFn: () => {
      const params = new URLSearchParams({ limit: String(pageSize), offset: String((page - 1) * pageSize) });
      if (status) params.set("status", status);
      return request<ApprovalsResponse>(`/v1/approvals?${params.toString()}`);
    },
    enabled,
  });
}

export function usePendingApprovalCount(enabled: boolean) {
  return useQuery({
    queryKey: ["approvals", "pending", "count"],
    queryFn: () => request<ApprovalsResponse>("/v1/approvals?status=pending&limit=1"),
    enabled,
    refetchInterval: 30_000,
  });
}

export interface ApprovalDetailResponse {
  approval: Approval;
  run: Run | null;
}
/** 单条审批详情：待处理期间定时刷新，以及时反映所属运行的状态变化 */
export function useApprovalDetail(approvalId: string | null) {
  return useQuery({
    queryKey: ["approval", approvalId],
    queryFn: () => request<ApprovalDetailResponse>(`/v1/approvals/${approvalId}`),
    enabled: !!approvalId,
    refetchInterval: (query) => (query.state.data?.approval.status === "pending" ? 10_000 : false),
  });
}

export function useAudit(enabled: boolean) {
  return useInfiniteQuery({
    queryKey: ["audit"],
    initialPageParam: 0,
    queryFn: ({ pageParam }) =>
      request<AuditResponse>(
        pageParam ? `/v1/audit?limit=${AUDIT_PAGE}&before_id=${pageParam}` : `/v1/audit?limit=${AUDIT_PAGE}`,
      ),
    getNextPageParam: (last) =>
      last.entries.length < AUDIT_PAGE ? undefined : last.entries[last.entries.length - 1].id,
    enabled,
  });
}

export function useUsage(days: number, scope: Scope = "me") {
  return useQuery({
    queryKey: ["usage", days, scope],
    queryFn: () => request<UsageResponse>(`/v1/usage?days=${days}&scope=${scope}`),
  });
}

export function useBudget(enabled: boolean) {
  return useQuery({
    queryKey: ["budget"],
    queryFn: () => request<BudgetResponse>("/v1/budget"),
    enabled,
  });
}

export function useMembers(enabled: boolean) {
  return useQuery({
    queryKey: ["members"],
    queryFn: () => request<MembersResponse>("/v1/members"),
    enabled,
  });
}

export function useAdminStatus(enabled: boolean) {
  return useQuery({
    queryKey: ["admin-status"],
    queryFn: async () => {
      try {
        const res = await request<AdminStatus>("/v1/admin/status");
        return { active_runs: res.active_runs, sandbox: res.sandbox };
      } catch (err) {
        // 兼容尚未重启的旧版后端，避免系统状态直接报 Not Found
        if (err instanceof ApiError && err.status === 404) {
          const legacy = await request<{ active_runs: number; sandbox: string }>("/v1/admin/workers");
          return { active_runs: legacy.active_runs ?? 0, sandbox: legacy.sandbox ?? "" };
        }
        throw err;
      }
    },
    enabled,
    refetchInterval: 15_000,
  });
}

// readyz 未就绪时返回 503，但响应体仍是 {ok, checks}，不是统一错误格式。
async function fetchReadyz(): Promise<ReadyzResponse> {
  const response = await fetch("/v1/readyz", { credentials: "include", headers: { Accept: "application/json" } });
  const data: unknown = await response.json().catch(() => undefined);
  if (data && typeof data === "object" && "checks" in data) return data as ReadyzResponse;
  throw new ApiError(response.status, "error", `就绪检查失败（HTTP ${response.status}）`, response.headers.get("X-Request-ID"));
}

export function useReadyz(enabled: boolean) {
  return useQuery({
    queryKey: ["readyz"],
    queryFn: fetchReadyz,
    enabled,
    refetchInterval: 15_000,
  });
}

export function useCreateSession() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CreateSessionBody) =>
      request<CreateSessionResponse>("/v1/sessions", { method: "POST", body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["sessions"] }),
  });
}

export function useUploadFile() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ sessionId, file }: { sessionId: string; file: File }) => {
      const form = new FormData();
      form.append("file", file);
      return request<UploadFileResponse>(`/v1/sessions/${sessionId}/files`, { method: "POST", body: form });
    },
    onSuccess: (_data, variables) => queryClient.invalidateQueries({ queryKey: ["session-files", variables.sessionId] }),
  });
}

export function useCreateRun() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ body, idempotencyKey }: { body: CreateRunBody; idempotencyKey: string }) =>
      request<CreateRunResponse>("/v1/runs", {
        method: "POST",
        body,
        headers: { "Idempotency-Key": idempotencyKey },
      }),
    onSuccess: (_data, variables) => {
      queryClient.invalidateQueries({ queryKey: ["sessions"] });
      queryClient.invalidateQueries({ queryKey: ["session-runs", variables.body.session_id] });
      queryClient.invalidateQueries({ queryKey: ["session-artifacts", variables.body.session_id] });
      queryClient.invalidateQueries({ queryKey: ["session-files", variables.body.session_id] });
    },
  });
}

export function useCancelRun() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ runId }: { runId: string }) =>
      request<RunResponse>(`/v1/runs/${runId}/cancel`, { method: "POST" }),
    onSuccess: (_data, variables) => queryClient.invalidateQueries({ queryKey: ["run", variables.runId] }),
  });
}

export function usePauseRun() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ runId }: { runId: string }) =>
      request<RunResponse>(`/v1/runs/${runId}/pause`, { method: "POST" }),
    onSuccess: (_data, variables) => queryClient.invalidateQueries({ queryKey: ["run", variables.runId] }),
  });
}

export interface DecideApprovalVariables {
  approvalId: string;
  runId: string;
  decision: Decision;
  note: string;
  editedAction?: EditedAction;
}

export function useDecideApproval() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ approvalId, decision, note, editedAction }: DecideApprovalVariables) =>
      request<DecideApprovalResponse>(`/v1/approvals/${approvalId}/decide`, {
        method: "POST",
        body: { decision, note, ...(editedAction ? { edited_action: editedAction } : {}) },
      }),
    onSuccess: (_data, variables) => {
      queryClient.invalidateQueries({ queryKey: ["approvals"] });
      queryClient.invalidateQueries({ queryKey: ["run", variables.runId] });
      queryClient.invalidateQueries({ queryKey: ["sessions"] });
    },
  });
}

export function useUpdateBudget() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: Budget) => request<BudgetResponse>("/v1/budget", { method: "PUT", body }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["budget"] });
      queryClient.invalidateQueries({ queryKey: ["usage"] });
    },
  });
}

export interface AddMemberBody {
  email: string;
  role: string;
  display_name?: string;
  workspace_id?: string | null;
  password?: string;
}

export interface UpdateMemberBody {
  role?: string;
  display_name?: string;
  workspace_id?: string | null;
}

export function useAddMember() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: AddMemberBody) =>
      request<AddMemberResponse>("/v1/members", { method: "POST", body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["members"] }),
  });
}

export function useUpdateMemberRole() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ userId, body }: { userId: string; body: UpdateMemberBody }) =>
      request<MemberResponse>(`/v1/members/${userId}`, { method: "PATCH", body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["members"] }),
  });
}

export function useRemoveMember() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ userId, workspaceId }: { userId: string; workspaceId: string | null }) =>
      request<{ ok: boolean }>(`/v1/members/${userId}${workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : ""}`, {
        method: "DELETE",
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["members"] }),
  });
}

export function useSetUserActive() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ userId, isActive }: { userId: string; isActive: boolean }) =>
      request<UserStateResponse>(`/v1/admin/users/${userId}`, { method: "PATCH", body: { is_active: isActive } }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["members"] }),
  });
}

// ---------------------------------------------------------------- 模型配置

export function useModels(enabled = true) {
  return useQuery({
    queryKey: ["models"],
    queryFn: () => request<ModelsResponse>("/v1/models"),
    enabled,
    staleTime: 60_000,
  });
}

export function useCreateModel() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: ModelProfileBody) =>
      request<{ model: ModelProfile }>("/v1/models", { method: "POST", body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["models"] }),
  });
}

export function useUpdateModel() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, body }: { id: string; body: ModelProfileBody }) =>
      request<{ model: ModelProfile }>(`/v1/models/${id}`, { method: "PATCH", body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["models"] }),
  });
}

export function useDeleteModel() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => request<{ deleted: boolean }>(`/v1/models/${id}`, { method: "DELETE" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["models"] }),
  });
}

export function useTestModel() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: ModelProfileBody & { id?: string }) =>
      request<{ result: ModelTestResult; model?: ModelProfile }>("/v1/models/test", { method: "POST", body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["models"] }),
  });
}

// ---------------------------------------------------------------- 自动化

export function useAutomations(scope: Scope = "me", enabled = true) {
  return useQuery({
    queryKey: ["automations", scope],
    queryFn: () => request<{ automations: Automation[]; total: number }>(`/v1/automations?scope=${scope}`),
    enabled,
  });
}

export function useSaveAutomation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, body }: { id?: string; body: AutomationBody }) =>
      id
        ? request<{ automation: Automation }>(`/v1/automations/${id}`, { method: "PATCH", body })
        : request<{ automation: Automation }>("/v1/automations", { method: "POST", body }),
    onSuccess: (_data, variables) => {
      queryClient.invalidateQueries({ queryKey: ["automations"] });
      if (variables.id) queryClient.invalidateQueries({ queryKey: ["automation-runs", variables.id] });
    },
  });
}

export function useDeleteAutomation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => request<{ deleted: boolean }>(`/v1/automations/${id}`, { method: "DELETE" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["automations"] }),
  });
}

// ---------------------------------------------------------------- 代码工作流

function invalidateHarness(queryClient: QueryClient, runId: string) {
  queryClient.invalidateQueries({ queryKey: ["harness-status", runId] });
  queryClient.invalidateQueries({ queryKey: ["harness-diff", runId] });
  queryClient.invalidateQueries({ queryKey: ["harness-checkpoints", runId] });
}

export function useHarnessStatus(runId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: ["harness-status", runId],
    queryFn: () => request<HarnessStatus>(`/v1/runs/${runId}/harness/status`),
    enabled: !!runId && enabled,
    refetchInterval: 10_000,
  });
}

export function useHarnessDiff(runId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: ["harness-diff", runId],
    queryFn: () => request<HarnessDiff>(`/v1/runs/${runId}/harness/diff?max_chars=40000`),
    enabled: !!runId && enabled,
  });
}

export function useHarnessCheckpoints(runId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: ["harness-checkpoints", runId],
    queryFn: () => request<HarnessCheckpointsResponse>(`/v1/runs/${runId}/harness/checkpoints?limit=50`),
    enabled: !!runId && enabled,
  });
}

export function useCreateHarnessCheckpoint(runId: string | undefined) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (message: string) =>
      request<HarnessCheckpointResponse>(`/v1/runs/${runId}/harness/checkpoint`, { method: "POST", body: { message } }),
    onSuccess: () => runId && invalidateHarness(queryClient, runId),
  });
}

export function useRestoreHarnessCheckpoint(runId: string | undefined) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: { commit: string; clean?: boolean; save_current?: boolean }) =>
      request<HarnessRestoreResponse>(`/v1/runs/${runId}/harness/restore`, { method: "POST", body }),
    onSuccess: () => runId && invalidateHarness(queryClient, runId),
  });
}

export function useRunAutomation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, body }: { id: string; body?: { payload?: unknown; input?: string } }) =>
      request<CreateRunResponse>(`/v1/automations/${id}/run`, { method: "POST", body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["automations"] }),
  });
}

export function useAutomationRuns(id: string | null) {
  return useQuery({
    queryKey: ["automation-runs", id],
    queryFn: () => request<{ runs: Run[]; total: number }>(`/v1/automations/${id}/runs`),
    enabled: !!id,
    refetchInterval: 10_000,
  });
}
