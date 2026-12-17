export const RUN_STATUS_LABEL: Record<string, string> = {
  queued: "排队中",
  running: "执行中",
  waiting_approval: "等你确认",
  paused: "已暂停",
  done: "已完成",
  needs_fix: "需修复",
  error: "执行失败",
  rejected: "已拒绝",
  cancelled: "已取消",
  expired: "已过期",
};

export const RUN_STATUS_HINT: Record<string, string> = {
  queued: "已提交，等待开始执行",
  running: "任务正在执行，执行记录会实时更新",
  waiting_approval: "有一项操作需要你确认后才会继续",
  paused: "已暂停，可以继续或取消",
  done: "已执行完成，可以查看生成的文件",
  needs_fix: "产物已生成，但未通过验收，请查看验收记录后修复",
  error: "执行过程中出错，展开详情查看原因",
  rejected: "操作被拒绝，运行已结束",
  cancelled: "已被取消",
  expired: "超过确认时限，运行已结束",
};

/** 状态的语义色：对应 CSS 变量 --success / --accent / --warning / --error / --text-3 */
export const RUN_STATUS_TONE: Record<string, string> = {
  queued: "neutral",
  running: "accent",
  waiting_approval: "warning",
  paused: "warning",
  done: "success",
  needs_fix: "warning",
  error: "error",
  rejected: "error",
  cancelled: "neutral",
  expired: "neutral",
};

export const APPROVAL_STATUS_LABEL: Record<string, string> = {
  pending: "待处理",
  approved: "已处理",
  rejected: "已拒绝",
  expired: "已过期",
  cancelled: "已关闭",
};

export const APPROVAL_STATUS_TONE: Record<string, string> = {
  pending: "warning",
  approved: "success",
  rejected: "error",
  expired: "neutral",
  cancelled: "neutral",
};

export const DECISION_LABEL: Record<string, string> = {
  approve: "批准",
  edit: "改参数后执行",
  reject: "拒绝",
  respond: "回复并继续",
};

/** 审批最终的处理方式（比状态更细：批准、改参、回复都属于「已处理」） */
export const DECISION_RESULT_LABEL: Record<string, string> = {
  approve: "已批准",
  edit: "已修改参数并执行",
  respond: "已回复，未执行",
  reject: "已拒绝",
  expired: "超时未处理",
  cancelled: "已自动关闭",
};

export const DECISION_HINT: Record<string, string> = {
  approve: "按给出的参数原样执行",
  edit: "先修改参数，再按修改后的内容执行",
  reject: "不执行这项操作，并结束本次运行",
  respond: "不执行，转达回复后换个做法继续",
};

export const ROLE_LABEL: Record<string, string> = {
  admin: "管理员",
  approver: "审批人",
  member: "成员",
  viewer: "只读成员",
};

export const SESSION_KIND_LABEL: Record<string, string> = {
  task: "任务",
  chat: "对话",
};

export const EVENT_KIND_LABEL: Record<string, string> = {
  status: "状态",
  message: "消息",
  tool_call: "调用工具",
  tool_result: "工具结果",
  plan: "计划",
  interrupt: "等待确认",
  error: "错误",
  subagent: "子任务",
  condense: "压缩上下文",
  usage: "用量",
  approval: "审批",
  artifact: "生成文件",
  reasoning: "思考",
  acceptance: "产物验收",
  stage: "阶段反馈",
  citation: "参考来源",
};

export const EVENT_KIND_TONE: Record<string, string> = {
  status: "neutral",
  message: "info",
  tool_call: "info",
  tool_result: "neutral",
  plan: "purple",
  interrupt: "warning",
  error: "error",
  subagent: "purple",
  condense: "neutral",
  usage: "success",
  approval: "warning",
  artifact: "success",
  reasoning: "purple",
  acceptance: "success",
  stage: "info",
  citation: "neutral",
};

/** 审批权限等级：写入运行，决定敏感操作是否会打断执行 */
export const APPROVAL_POLICY_LABEL: Record<string, string> = {
  untrusted: "手动审批",
  "on-request": "自动审批",
  never: "完全访问",
};

export const APPROVAL_POLICY_HINT: Record<string, string> = {
  untrusted: "手动审批：写文件、改文件、删除与执行命令前都先征求你的确认",
  "on-request": "自动审批：普通操作自动放行，敏感操作再向你确认",
  never: "完全访问：不再弹出审批，直接执行所有操作，请谨慎使用",
};

export const TOOL_LABEL: Record<string, string> = {
  write_file: "写入文件",
  edit_file: "修改文件",
  read_file: "读取文件",
  ls: "列出目录",
  glob: "查找文件",
  grep: "搜索内容",
  execute: "执行命令",
  bash: "执行命令",
  terminal: "执行命令",
  task: "委派子任务",
  file_editor: "编辑文件",
  str_replace_editor: "编辑文件",
  str_replace_based_edit_tool: "编辑文件",
  view: "查看文件",
  finish: "结束任务",
  office_verify_budget: "核对预算分析",
  office_profile_xlsx: "检查表格文件",
  office_profile_pptx: "检查演示文稿",
};

export const TOOL_CALL_STATUS_LABEL: Record<string, string> = {
  ok: "成功",
  error: "失败",
};

export const ACTOR_LABEL: Record<string, string> = {
  user: "用户",
  worker: "系统任务",
  system: "系统",
};

/** 审计日志里的动作：对象.动作 → 一句话 */
export const ACTION_LABEL: Record<string, string> = {
  "auth.login": "登录",
  "auth.logout": "登出",
  "auth.switch_tenant": "切换组织",
  "member.add": "添加成员",
  "member.update": "修改成员信息",
  "member.profile_update": "修改成员信息",
  "member.role_update": "调整成员角色",
  "member.remove": "移除成员",
  "member.set_active": "启用或停用账号",
  "user.activate": "启用账号",
  "user.deactivate": "停用账号",
  "session.create": "新建会话",
  "session.update": "更新会话",
  "session.delete": "删除会话",
  "run.create": "发起运行",
  "run.queued": "运行入队",
  "run.running": "开始执行",
  "run.waiting_approval": "等待确认",
  "run.paused": "暂停运行",
  "run.done": "运行完成",
  "run.needs_fix": "运行需修复",
  "run.error": "运行失败",
  "run.rejected": "运行被拒绝",
  "run.cancelled": "取消运行",
  "run.expired": "运行超时",
  "run.cancel": "请求取消",
  "run.pause": "请求暂停",
  "approval.approve": "批准操作",
  "approval.reject": "拒绝操作",
  "approval.edit": "修改参数后执行",
  "approval.respond": "回复并继续",
  "approval.expired": "审批超时",
  "approval.cancelled": "审批关闭",
  "budget.update": "更新预算",
  "workspace.context.update": "更新工作区说明",
  "file.upload": "上传文件",
  "file.delete": "移除上传文件",
  "artifact.download": "下载产物",
  "artifact.read": "预览产物",
  "model.create": "添加模型",
  "model.update": "更新模型",
  "model.delete": "删除模型",
  "automation.create": "新建定时任务",
  "automation.update": "更新定时任务",
  "automation.delete": "删除定时任务",
  "automation.trigger": "触发定时任务",
  "tool.call": "调用工具",
};

export function runStatusLabel(status: string | null | undefined): string {
  if (!status) return "尚未运行";
  return RUN_STATUS_LABEL[status] ?? status;
}

export function approvalStatusLabel(status: string | null | undefined): string {
  if (!status) return "-";
  return APPROVAL_STATUS_LABEL[status] ?? status;
}

export function toolLabel(name: string | null | undefined): string {
  if (!name) return "操作";
  return TOOL_LABEL[name] ?? name;
}

export function actionLabel(action: string | null | undefined): string {
  if (!action) return "-";
  if (ACTION_LABEL[action]) return ACTION_LABEL[action];
  const [object, verb] = action.split(".");
  return verb ? `${object} · ${verb}` : action;
}
