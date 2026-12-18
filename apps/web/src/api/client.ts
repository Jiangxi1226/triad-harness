import { feedback } from "../lib/feedback";
import { conciseErrorMessage } from "../lib/errors";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;
  readonly details: unknown;

  constructor(
    status: number,
    code: string,
    message: string,
    requestId: string | null = null,
    details: unknown = undefined,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
    this.details = details;
  }
}

const CSRF_COOKIE = "platform_session_csrf";
const MUTATING = new Set(["POST", "PUT", "PATCH", "DELETE"]);

let csrfToken: string | null = null;
let unauthorizedHandler: (() => void) | null = null;

export function onUnauthorized(handler: (() => void) | null) {
  unauthorizedHandler = handler;
}

export function setCsrfToken(token: string | null) {
  csrfToken = token;
}

export function readCsrfCookie(): string | null {
  const match = document.cookie.match(new RegExp(`(?:^|;\\s*)${CSRF_COOKIE}=([^;]*)`));
  return match ? decodeURIComponent(match[1]) : null;
}

export function getCsrfToken(): string | null {
  return csrfToken ?? readCsrfCookie();
}

export type HttpMethod = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

export interface RequestOptions {
  method?: HttpMethod;
  body?: unknown;
  headers?: Record<string, string>;
  signal?: AbortSignal;
}

function parseError(status: number, data: unknown, requestId: string | null): ApiError {
  if (data && typeof data === "object" && "error" in data) {
    const error = (data as { error: Record<string, unknown> }).error;
    return new ApiError(
      status,
      String(error.code ?? "error"),
      String(error.message ?? "请求失败"),
      requestId,
      error.details,
    );
  }
  return new ApiError(status, "error", `请求失败（HTTP ${status}）`, requestId);
}

async function fetchWithNetworkGuard(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  try {
    return await fetch(input, init);
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError(0, "network_error", "网络连接失败，请检查网络后重试");
  }
}

/** 登录口令错误也是 401，但属于登录失败而非会话失效，不应触发全局登出。 */
const AUTH_ATTEMPT_PATHS = new Set(["/v1/auth/login"]);

function notifyUnauthorized(path: string, status: number) {
  if (status !== 401) return;
  if (AUTH_ATTEMPT_PATHS.has(path.split("?")[0])) return;
  unauthorizedHandler?.();
}

async function readJson(response: Response): Promise<unknown> {
  const text = await response.text();
  if (!text) return undefined;
  try {
    return JSON.parse(text);
  } catch {
    return undefined;
  }
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const method = options.method ?? "GET";
  const headers: Record<string, string> = { Accept: "application/json", ...(options.headers ?? {}) };
  let body: BodyInit | undefined;
  if (options.body instanceof FormData) {
    body = options.body;
  } else if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(options.body);
  }
  if (MUTATING.has(method)) {
    const token = getCsrfToken();
    if (token) headers["X-CSRF-Token"] = token;
  }
  const response = await fetchWithNetworkGuard(path, { method, headers, body, credentials: "include", signal: options.signal });
  const requestId = response.headers.get("X-Request-ID");
  const data = await readJson(response);
  if (!response.ok) {
    notifyUnauthorized(path, response.status);
    throw parseError(response.status, data, requestId);
  }
  return data as T;
}

export async function requestText(path: string): Promise<string> {
  const response = await fetchWithNetworkGuard(path, { credentials: "include", headers: { Accept: "text/plain, application/json" } });
  if (!response.ok) {
    const requestId = response.headers.get("X-Request-ID");
    const data = await readJson(response);
    notifyUnauthorized(path, response.status);
    throw parseError(response.status, data, requestId);
  }
  return response.text();
}

export async function requestBlob(path: string): Promise<{ blob: Blob; headers: Headers }> {
  const response = await fetchWithNetworkGuard(path, { credentials: "include" });
  if (!response.ok) {
    const requestId = response.headers.get("X-Request-ID");
    const data = await readJson(response);
    notifyUnauthorized(path, response.status);
    throw parseError(response.status, data, requestId);
  }
  return { blob: await response.blob(), headers: response.headers };
}

export function showApiError(error: unknown) {
  if (error instanceof ApiError) {
    console.error(`[api] ${error.code} ${error.message} request_id=${error.requestId ?? "-"}`, error.details ?? "");
    feedback.error(conciseErrorMessage(error));
    return;
  }
  if (error instanceof Error) {
    console.error(error);
    feedback.error(conciseErrorMessage({ message: error.message }));
    return;
  }
  feedback.error("发生未知错误");
}

export async function sha256Hex(blob: Blob): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", await blob.arrayBuffer());
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}
