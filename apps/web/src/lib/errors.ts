/** 把模型、网络和运行时错误翻译成一句能看懂的话；原始报错留给「查看技术详情」。 */

export type ErrorKind =
  | "rate_limit"
  | "quota"
  | "auth"
  | "timeout"
  | "network"
  | "context"
  | "model"
  | "upstream"
  | "tool"
  | "unknown";

export interface ErrorExplanation {
  kind: ErrorKind;
  title: string;
  summary: string;
  hint?: string;
  detail: string;
}

const MAX_DETAIL = 6000;

function clip(value: string, max: number): string {
  const text = value.trim();
  return text.length > max ? `${text.slice(0, max)}…` : text;
}

function firstLine(text: string): string {
  return text.split(/\r?\n/).map((line) => line.trim()).find(Boolean) ?? "";
}

function lastExceptionLine(text: string): string {
  const lines = text.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  for (let index = lines.length - 1; index >= 0; index -= 1) {
    if (/^(?:[A-Za-z_][\w.]*(?:Error|Exception)|Exception|Error):/.test(lines[index])) return lines[index];
  }
  return "";
}

function embeddedMessage(text: string): string {
  const match = text.match(/"message"\s*:\s*"((?:\\.|[^"\\])*)"/);
  if (!match) return "";
  try {
    return String(JSON.parse(`"${match[1]}"`));
  } catch {
    return match[1];
  }
}

/** 429、网络、鉴权等常见故障给出固定解释，其余按原文摘要 */
export function explainError(raw: string, fallbackTitle = "执行出错"): ErrorExplanation {
  const text = (raw ?? "").trim();
  const detail = clip(text || fallbackTitle, MAX_DETAIL);
  const lower = text.toLowerCase();
  const core = clip(embeddedMessage(text) || lastExceptionLine(text) || firstLine(text) || fallbackTitle, 180);

  if (/(?:http|status(?:_code)?|error|code)[^\n]{0,24}429\b|\b429\s+(?:too many|rate)|rate.?limit|too many requests|请求过于频繁|限流|throttl/.test(lower)) {
    return {
      kind: "rate_limit",
      title: "模型服务限流",
      summary: "模型请求被限流（429），本次运行已停止。稍等片刻重试即可。",
      hint: "如果频繁出现，请检查模型的并发上限或额度配置。",
      detail,
    };
  }
  if (/insufficient.?quota|quota.?exceeded|exceeded your current quota|余额不足|配额不足|额度已用完/.test(lower)) {
    return {
      kind: "quota",
      title: "模型额度不足",
      summary: "模型额度已用完，本次运行已停止。补充额度或更换模型后再试。",
      hint: "可在「用量」里查看本月消耗与预算。",
      detail,
    };
  }
  if (/(?:http|status(?:_code)?|error|code)[^\n]{0,24}401\b|\b401\s+unauthorized\b|unauthorized|invalid.?api.?key|authentication|鉴权失败|密钥无效/.test(lower)) {
    return {
      kind: "auth",
      title: "模型鉴权失败",
      summary: "模型密钥无效或已过期，请在模型配置里更新密钥。",
      hint: "错误码通常为 401 Unauthorized。",
      detail,
    };
  }
  if (/context.?length|maximum context|token.?limit|上下文.*(超|过)长/.test(lower)) {
    return {
      kind: "context",
      title: "上下文超长",
      summary: "本轮上下文超过模型上限，请精简附件或拆成多轮再试。",
      detail,
    };
  }
  if (/(?:http|status(?:_code)?|error|code)[^\n]{0,20}504\b|\b504\s+gateway|timeout|timed out|超时/.test(lower)) {
    return {
      kind: "timeout",
      title: "模型请求超时",
      summary: "模型在限定时间内没有返回，本次运行已停止。可以稍后重试。",
      detail,
    };
  }
  if (/connection|connect|network|dns|ssl|certificate|econn|网络|连接失败/.test(lower)) {
    return {
      kind: "network",
      title: "网络连接失败",
      summary: "无法连接到模型或工具服务，请检查网络与代理设置后重试。",
      detail,
    };
  }
  if (/model.?not.?found|does not exist|no such model|模型不存在|模型未找到/.test(lower)) {
    return {
      kind: "model",
      title: "模型不可用",
      summary: "所选模型不存在或已下线，请换一个模型再试。",
      detail,
    };
  }
  if (/traceback \(most recent call last\)/.test(lower)) {
    return {
      kind: "unknown",
      title: fallbackTitle,
      summary: clip(core || "执行过程发生异常，本次运行已停止。", 180),
      hint: "展开技术详情可以看到完整堆栈。",
      detail,
    };
  }
  return {
    kind: "unknown",
    title: fallbackTitle,
    summary: clip(core || "执行过程发生异常，本次运行已停止。", 180),
    hint: text.length > 240 ? "展开技术详情可以看到完整报错。" : undefined,
    detail,
  };
}

function isSafeMessage(message: string): boolean {
  return Boolean(message) && message.length <= 120 && !/traceback|\{|\n|\r/i.test(message);
}

/** 接口层的错误提示：优先保留后端具体原因，泛化或含堆栈的文本才用固定兜底，避免误报 */
export function conciseErrorMessage(input: { status?: number; code?: string; message?: string }): string {
  const { status, code } = input;
  const message = (input.message ?? "").trim();
  const safe = isSafeMessage(message);
  if (status === undefined) {
    // 非接口异常（前端运行时错误）：中文业务提示直接展示，其余给通用兜底，不再一律误报为网络失败
    if (safe && /[\u4e00-\u9fa5]/.test(message)) return message;
    if (/failed to fetch|networkerror|load failed|network request failed/i.test(message)) return "网络连接失败，请检查网络后重试";
    return "操作失败，请稍后重试";
  }
  if (status === 0) return "网络连接失败，请检查网络后重试";
  if (status === 401) {
    // 登录口令错误同样是 401，要展示后端的具体原因；只有会话失效才提示重新登录
    if (code === "invalid_credentials" || /口令|密码|账号|credential/i.test(message)) {
      return safe ? message : "邮箱或口令不正确";
    }
    return "登录状态已失效，请重新登录";
  }
  if (status === 429) {
    return safe && /[\u4e00-\u9fa5]/.test(message) ? message : "请求过于频繁（429），请稍后再试";
  }
  if (status >= 500) {
    // 未处理异常等通用 5xx 不暴露内部细节，其余明确的中文业务错误保留原文
    return safe && code !== "internal_error" && /[\u4e00-\u9fa5]/.test(message) ? message : "服务暂时不可用，请稍后重试";
  }
  if (safe) return message;
  return explainError(message || `请求失败（HTTP ${status}）`).summary;
}
