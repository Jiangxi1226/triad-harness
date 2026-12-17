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

  if (/429|rate.?limit|too many requests|请求过于频繁|限流|throttl/.test(lower)) {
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
  if (/401|unauthorized|invalid.?api.?key|authentication|鉴权失败|密钥无效/.test(lower)) {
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
  if (/timeout|timed out|504|超时/.test(lower)) {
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

/** 接口层的错误提示：状态码优先，避免把后端原始堆栈弹到 toast 里 */
export function conciseErrorMessage(input: { status?: number; code?: string; message?: string }): string {
  const status = input.status ?? 0;
  const message = (input.message ?? "").trim();
  if (status === 0) return "网络连接失败，请检查网络后重试";
  if (status === 401) return "登录状态已失效，请重新登录";
  if (status === 429) return "请求过于频繁（429），请稍后再试";
  if (status >= 500) return "服务暂时不可用，请稍后重试";
  if (message && message.length <= 120 && !/traceback|\{|\n/i.test(message)) return message;
  return explainError(message || `请求失败（HTTP ${status}）`).summary;
}
