import type { paths } from "./schema";

export type HttpMethod = "get" | "post" | "put" | "patch" | "delete";

type Operation<P extends keyof paths, M extends HttpMethod> = NonNullable<paths[P]>[M];

// 从 openapi 生成的 paths 里取出 200/201 的 JSON 响应体；后端多数返回 dict[str, Any]，这里得到索引签名后再与领域类型交叉。
export type OpenApiBody<P extends keyof paths, M extends HttpMethod> = Operation<P, M> extends {
  responses: { 200: { content: { "application/json": infer B } } };
}
  ? B
  : Operation<P, M> extends { responses: { 201: { content: { "application/json": infer B } } } }
    ? B
    : never;

export type Role = "admin" | "approver" | "member" | "viewer";

export interface Membership {
  tenant_id: string;
  tenant_slug: string;
  tenant_name: string;
  workspace_id: string | null;
  workspace_name: string | null;
  role: string;
}

export interface User {
  user_id: string;
  email: string;
  display_name: string;
  tenant_id: string;
  tenant_slug: string;
  tenant_name: string;
  role: Role | null;
  memberships: Membership[];
}

export type Permissions = Record<string, string[]>;

export type RunStatus =
  | "queued"
  | "running"
  | "waiting_approval"
  | "paused"
  | "done"
  | "needs_fix"
  | "error"
  | "rejected"
  | "cancelled"
  | "expired";

export const TERMINAL_RUN_STATUSES: readonly RunStatus[] = ["done", "needs_fix", "error", "rejected", "cancelled", "expired"];

export function isTerminalStatus(status: string | null | undefined): boolean {
  return !!status && (TERMINAL_RUN_STATUSES as readonly string[]).includes(status);
}

export type SessionKind = "task" | "chat";

export interface Session {
  id: string;
  workspace_id: string;
  owner_id: string;
  runtime: string;
  title: string;
  kind: SessionKind;
  meta: Record<string, unknown>;
  last_status: RunStatus | null;
  run_count: number | null;
  pinned_at: string | null;
  archived_at: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export type ArchivedFilter = "false" | "true" | "all";

export interface PatchSessionBody {
  title?: string;
  pinned?: boolean;
  archived?: boolean;
}

export interface BatchSessionsResponse {
  results: Record<string, { ok: boolean; error?: string; code?: string; events?: number; artifacts?: number; runs?: number; cancelled_runs?: number }>;
  objects_removed?: number;
}

export interface Skill {
  name: string;
  description: string;
  content?: string;
}

export interface WorkspaceContext {
  id: string;
  slug: string;
  name: string;
  instructions: string;
  skills: Skill[];
}

export type Scope = "me" | "all";

export interface Overview {
  days: { day: string; total: number; by_status: Record<string, number> }[];
  active_runs: number;
  sessions: number;
  pending_approvals: number | null;
  scope: Scope;
}

export interface Run {
  id: string;
  session_id: string;
  workspace_id: string;
  owner_id: string;
  runtime: string;
  kind: SessionKind;
  scenario: string;
  sandbox: string;
  status: RunStatus;
  input: string;
  error: string | null;
  cancel_requested: boolean;
  event_seq: number;
  tool_calls: number;
  artifact_count: number | null;
  artifact_digest: string | null;
  event_digest: string | null;
  meta: Record<string, unknown>;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export const EVENT_KINDS = [
  "status",
  "message",
  "tool_call",
  "tool_result",
  "plan",
  "interrupt",
  "error",
  "subagent",
  "condense",
  "usage",
  "approval",
  "artifact",
  "reasoning",
  "acceptance",
  "stage",
  "citation",
  "ask",
] as const;

export type ApprovalPolicy = "untrusted" | "on-request" | "never";

export interface RunEvent {
  seq: number;
  kind: string;
  ts: number;
  agent: string;
  title: string;
  body: string;
  data: Record<string, unknown>;
}

export interface Artifact {
  id: string;
  run_id: string;
  session_id: string;
  name: string;
  size: number;
  sha256: string;
  content_type: string;
  /** 这次运行里是新增还是更新的文件；旧版本的运行没有记录 */
  change: "added" | "modified" | null;
  created_at: string | null;
  download_url: string;
  content_url: string;
}

export type ApprovalStatus = "pending" | "approved" | "rejected" | "expired" | "cancelled";

export type Decision = "approve" | "edit" | "reject" | "respond";

export interface EditedAction {
  name: string;
  args: Record<string, unknown>;
}

export interface ActionRequest {
  name: string;
  args: Record<string, unknown>;
  description?: string;
}

export interface Approval {
  id: string;
  run_id: string;
  session_id: string;
  workspace_id: string;
  title: string;
  summary: string;
  status: ApprovalStatus;
  decision: Decision | "expired" | "cancelled" | null;
  edited_action: EditedAction | null;
  decided_by: string | null;
  note: string | null;
  created_at: string | null;
  decided_at: string | null;
  expires_at: string | null;
  run_status: RunStatus | null;
  session_title?: string | null;
  allowed_decisions: Decision[];
  runtime?: string | null;
}

export interface SessionFile {
  id: string;
  filename: string;
  size: number;
  sha256: string;
  content_type: string;
  consumed: boolean;
  created_at: string | null;
}

export interface Scenario {
  id: string;
  title: string;
  seed: string | null;
  flows: string[];

  prompt?: string;
}

export interface RuntimeHarnessCapabilities {
  checkpoint: string;
  mcp_tools: string;
  approval: string;
  sandbox: string;
}

export interface Catalog {
  runtimes: string[];
  scenarios: Scenario[];
  sandbox: { backend: string; label: string; isolated: boolean };
  limits: {
    max_run_seconds: number;
    max_tool_calls_per_run: number;
    approval_timeout_seconds: number;
  };
}

export type ModelProtocol = "anthropic" | "openai";

export interface ModelProfile {
  id: string;
  name: string;
  protocol: ModelProtocol;
  protocol_label: string;
  base_url: string;
  model: string;
  api_key_hint: string | null;
  /** 来源分组：模型切换里按它分目录（如「百炼 · 默认业务空间」「AITO」） */
  group_name: string | null;
  /** 计费倍率：相对通义千问 Max 输入单价的倍数，只用于展示；没有公开单价时为 null */
  price_factor: number | null;
  price_input_per_1m: number;
  price_output_per_1m: number;
  /** 实际用于计费的单价：显式单价为 0 时按计费倍率折算（元 / 百万 token） */
  effective_price_input_per_1m?: number;
  effective_price_output_per_1m?: number;
  currency?: string;
  enabled: boolean;
  is_default: boolean;
  last_check_at: string | null;
  last_check_ok: boolean | null;
  last_check_message: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface ModelsResponse {
  models: ModelProfile[];
  default_model_id: string | null;
  platform: { model: string; label: string };
}

export interface ModelProfileBody {
  name?: string;
  protocol?: ModelProtocol;
  base_url?: string;
  model?: string;
  api_key?: string;
  inherit_key_from?: string;
  group_name?: string | null;
  price_factor?: number | null;
  price_input_per_1m?: number;
  price_output_per_1m?: number;
  enabled?: boolean;
  is_default?: boolean;
}

export interface ModelTestResult {
  ok: boolean;
  latency_ms: number;
  message: string;
  reported_model?: string | null;
}

export interface Automation {
  id: string;
  workspace_id: string;
  owner_id: string;
  name: string;
  runtime: string;
  scenario: string;
  scenario_title: string;
  prompt: string;
  schedule: string | null;
  schedule_label: string;
  enabled: boolean;
  webhook_path: string | null;
  next_run_at: string | null;
  last_run_at: string | null;
  last_run_id: string | null;
  last_status: RunStatus | null;
  run_count: number;
  created_at: string | null;
}

export interface AutomationBody {
  name?: string;
  runtime?: string;
  scenario?: string;
  prompt?: string;
  schedule?: string | null;
  enabled?: boolean;
  webhook?: boolean;
  workspace_id?: string;
}

export interface ToolCall {
  id: string;
  run_id: string | null;
  session_id: string | null;
  /** 发起这次运行的人；按运行查且不是自己的运行时可能为空 */
  owner_id: string | null;
  tool: string;
  args: Record<string, unknown>;
  status: string;
  duration_ms: number | null;
  result_size: number | null;
  truncated: boolean;
  error: string | null;
  ts: string | null;
}

export interface AuditEntry {
  id: number;
  ts: string | null;
  actor_id: string | null;
  actor_type: string | null;
  action: string;
  resource_type: string;
  resource_id: string | null;
  ip: string | null;
  detail: Record<string, unknown>;
}

export interface UsageDay {
  day: string;
  prompt_tokens: number;
  completion_tokens: number;
  cost_usd: number;
  models: Record<string, number>;
}

export interface Budget {
  monthly_limit_usd: number;
  hard_stop: boolean;
  spent_usd?: number;
}

export interface UsageModelRow {
  model: string;
  requests: number;
  prompt_tokens: number;
  completion_tokens: number;
  tokens: number;
  cost_usd: number;
  /** 运行记录已不存在的历史用量（例如导入的评测数据或已删除会话） */
  orphan_requests: number;
  orphan_tokens: number;
}

export interface UsageSummary {
  scope: Scope;
  requests: number;
  total_tokens: number;
  cost_usd: number;
  month_cost_usd: number;
  by_day: UsageDay[];
  by_model?: UsageModelRow[];
  unattributed?: { requests: number; tokens: number };
  budget: Budget | null;
  remaining_usd: number | null;
}

export interface Member {
  user_id: string;
  email: string;
  display_name: string;
  is_active: boolean;
  role: string;
  workspace_id: string | null;
  workspace_name: string | null;
}

export interface AdminStatus {
  active_runs: number;
  sandbox: string;
}

export interface Readyz {
  ok: boolean;
  checks: Record<string, string>;
}

export interface CreateSessionBody {
  runtime: string;
  title?: string;
  kind?: SessionKind;
  workspace_id?: string | null;
}

export interface CreateRunBody {
  session_id: string;
  input: string;
  scenario: string;
  model_profile_id?: string | null;
  /** 审批权限：untrusted 每次敏感操作都确认，on-request 按需确认，never 全自动 */
  approval_policy?: ApprovalPolicy;
  /** 本轮附带的图片（会话文件 ID），最多 4 张 */
  images?: string[];
  /** 是否允许联网搜索；不传时用平台默认 */
  web_search?: boolean;
  /** 金融数据工具默认内置启用；仅显式传 false 时关闭 */
  finance?: boolean;
  /** 计划模式：只产出计划，不执行工具调用 */
  plan_mode?: boolean;
}

export type LoginResponse = OpenApiBody<"/v1/auth/login", "post"> & { user: User; csrf_token: string };
export type MeResponse = OpenApiBody<"/v1/auth/me", "get"> & {
  user: User;
  permissions: Permissions;
  csrf_token: string | null;
};
export type CatalogResponse = OpenApiBody<"/v1/catalog", "get"> & Catalog;
export type WorkspacesResponse = OpenApiBody<"/v1/workspaces", "get"> & {
  workspaces: { id: string; slug: string; name: string }[];
};
export type SessionsResponse = OpenApiBody<"/v1/sessions", "get"> & {
  sessions: Session[];
  total: number;
};
export type CreateSessionResponse = OpenApiBody<"/v1/sessions", "post"> & { session: Session };
export type SessionResponse = OpenApiBody<"/v1/sessions/{session_id}", "get"> & {
  session: Session;
  recent_runs: Run[];
};
export type SessionRunsResponse = OpenApiBody<"/v1/sessions/{session_id}/runs", "get"> & {
  runs: Run[];
  total: number;
};
export type SessionFilesResponse = OpenApiBody<"/v1/sessions/{session_id}/files", "get"> & { files: SessionFile[] };
/** 会话工作区里现存的文件：每次运行只归档本轮新增或更新的文件，这里是从新到旧合并后的最新一份 */
export type SessionArtifactsResponse = OpenApiBody<"/v1/sessions/{session_id}/artifacts", "get"> & { files: Artifact[]; total: number; run_count: number };
export type DeleteFileResponse = OpenApiBody<"/v1/sessions/{session_id}/files/{file_id}", "delete"> & { deleted: boolean };
export type UploadFileResponse = OpenApiBody<"/v1/sessions/{session_id}/files", "post"> & { file: SessionFile };
export type CreateRunResponse = OpenApiBody<"/v1/runs", "post"> & { run: Run; replayed: boolean };
export type RunDetailResponse = OpenApiBody<"/v1/runs/{run_id}", "get"> & {
  run: Run;
  artifacts: Artifact[];
  approvals: Approval[];
};
export type RunResponse = OpenApiBody<"/v1/runs/{run_id}/cancel", "post"> & { run: Run };
export type EventsResponse = OpenApiBody<"/v1/runs/{run_id}/events", "get"> & {
  events: RunEvent[];
  status: RunStatus;
  last_seq: number;
};
export type DigestResponse = OpenApiBody<"/v1/runs/{run_id}/digest", "get"> & {
  run_id: string;
  status: RunStatus;
  artifact_digest: string | null;
  artifact_digest_recomputed: string | null;
  event_digest: string | null;
  event_digest_recomputed: string | null;
  event_count: number;
  artifact_count: number;
};
export type ApprovalsResponse = OpenApiBody<"/v1/approvals", "get"> & { approvals: Approval[]; total: number };
export type DecideApprovalResponse = OpenApiBody<"/v1/approvals/{approval_id}/decide", "post"> & {
  approval: Approval;
  queue_job_id?: number | string | null;
};
export type AuditResponse = OpenApiBody<"/v1/audit", "get"> & { entries: AuditEntry[] };
export type UsageResponse = OpenApiBody<"/v1/usage", "get"> & UsageSummary;
export type BudgetResponse = OpenApiBody<"/v1/budget", "get"> & { budget: Budget | null };
export type ToolCallsResponse = OpenApiBody<"/v1/tool-calls", "get"> & { tool_calls: ToolCall[]; scope: Scope };
export type MembersResponse = OpenApiBody<"/v1/members", "get"> & { members: Member[]; roles: string[] };
export type AddMemberResponse = OpenApiBody<"/v1/members", "post"> & {
  member: { user_id: string; email: string; display_name: string; role: string; workspace_id: string | null; created: boolean };
};
export type MemberResponse = OpenApiBody<"/v1/members/{user_id}", "patch"> & { member: Member };
export type UserStateResponse = OpenApiBody<"/v1/admin/users/{user_id}", "patch"> & {
  user: { user_id: string; email: string; is_active: boolean };
};
export type ReadyzResponse = OpenApiBody<"/v1/readyz", "get"> & Readyz;

export interface HarnessChange {
  status: string;
  path: string;
  from?: string;
}

export interface HarnessStatus {
  ok: boolean;
  workspace: string;
  git_dir: string;
  branch: string | null;
  head: string | null;
  head_full: string | null;
  checkpoint_count: number;
  dirty: boolean;
  counts: Record<string, number>;
  changes: HarnessChange[];
  changes_truncated: boolean;
}

export interface HarnessDiff {
  ok: boolean;
  head: string | null;
  patch: string;
  truncated: boolean;
}

export interface HarnessCheckpoint {
  commit: string;
  short: string;
  timestamp: string | null;
  message: string;
}

export interface HarnessCheckpointsResponse {
  ok: boolean;
  checkpoints: HarnessCheckpoint[];
}

export interface HarnessCheckpointResponse {
  ok: boolean;
  commit: string;
  short: string;
  message: string;
  timestamp: string | null;
  files: string[];
  file_count: number;
}

export interface HarnessRestoreResponse {
  ok: boolean;
  target: string;
  commit: string;
  previous: string | null;
  saved: HarnessCheckpoint | null;
  clean: boolean;
  removed_untracked: string[];
}
