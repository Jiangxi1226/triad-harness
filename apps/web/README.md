# Triad Web 前端

Vite + React 18 + TypeScript（strict）+ Ant Design 5 + TanStack Query v5 + Zustand + react-router-dom v6。所有数据都来自运行中的控制面 API。

## 脚本

```bash
npm install        # 安装依赖（会提交 package-lock.json）
npm run dev        # 开发服务器 http://127.0.0.1:5173，/v1 与 /openapi.json 代理到控制面
npm run build      # tsc --noEmit + vite build，产物在 dist/
npm run preview    # 本地预览构建产物
npm run gen:types  # 从运行中的 API 生成 src/api/schema.d.ts（需要 API 在线）
```

`src/api/schema.d.ts` 已提交，构建时不需要 API 在线。修改后端接口后重新执行 `npm run gen:types`，领域类型在 `src/api/types.ts` 中与 OpenAPI 的 `paths` 类型交叉得到。

## 指向另一个 API

开发服务器默认代理到 `http://127.0.0.1:8000`。通过环境变量 `VITE_API_PROXY` 修改代理目标（写入 `.env.local` 或在命令行设置均可）：

```
VITE_API_PROXY=http://10.0.0.8:8000
```

生产环境由 nginx 托管 `dist/` 并在同一Origin 下把 `/v1` 反向代理到控制面，前端不需要任何额外配置：所有请求都是同源相对路径，并带 `credentials: "include"`。SSE 路径 `/v1/runs/{id}/stream` 需要关闭代理缓冲（`proxy_buffering off` 或透传 `X-Accel-Buffering: no`）。

## 认证与 CSRF

- 会话令牌只存在于 HttpOnly Cookie `platform_session`，JavaScript 读不到，也不会出现在请求头里。
- 登录：`POST /v1/auth/login {email,password,tenant_id?}` → `{user,csrf_token}`；之后前端再请求 `GET /v1/auth/me` 取得 `permissions`（登录响应不含）。
- 双提交 Cookie：控制面另下发一个可读 Cookie `platform_session_csrf`，前端在每个 `POST/PUT/PATCH/DELETE` 请求上通过 `X-CSRF-Token` 头原样带回（`src/api/client.ts`）。切换租户会同时刷新会话与 CSRF Cookie，前端随后重新读取 `/v1/auth/me`。
- 收到 401 时清空认证状态并跳转 `/login`。错误体统一为 `{error:{code,message,request_id,details?}}`，界面展示 `message`，控制台输出 `request_id`。
- 只支持本地账号登录；成员由管理员在「管理 → 成员」里添加，新账号必须给初始密码。

## 权限

`src/lib/can.ts` 的 `can(obj, act)` 读取 `/v1/auth/me` 返回的 `permissions`（`{ "<role>": ["<obj>:<act>", ...] }`，规则来自后端静态角色表 `rbac.ROLE_POLICIES`，管理员为通配 `.*`），按当前 `user.role` 匹配。菜单、按钮（取消/暂停、审批决断、预算编辑、添加成员、工具调用）与页面都据此显示或隐藏；服务端仍然是最终权限判定方。

## 目录

```
src/api/        client.ts（fetch 封装、ApiError、CSRF）、queries.ts（TanStack hooks）、types.ts、schema.d.ts
src/stores/     auth.ts（Zustand：用户、权限、登录/登出/切换租户）
src/hooks/      useRunEvents.ts（SSE + 快照 + 退避重连）、useDebouncedValue.ts
src/lib/        can.ts、format.ts、labels.ts、code.ts、id.ts、feedback.ts、queryClient.ts
src/components/ AppShell、EventStream/EventRow（虚拟列表）、Markdown（DOMPurify）、JsonEditor（只读查看器，按需加载 MonacoViewer）、ApprovalActions 等
src/pages/      登录、首页、对话、审批、定时任务、用量、运行分析、技能、记忆、上下文、Hook、权限、沙箱、工具与 MCP、多代理协作、系统配置、操作日志、成员管理
```

## 事件流

`useRunEvents(runId)` 先用 `GET /v1/runs/{id}/events?after=0` 取快照，再用原生 `EventSource` 订阅 `/stream?after=<lastSeq>`；按 `seq` 去重排序，出错后按指数退避重连，收到 `event: eof` 后停止并刷新运行详情。`message` 正文视为不可信内容：DOMPurify 去掉所有 HTML 标签后由 react-markdown（remark-gfm）渲染，链接强制 `target="_blank" rel="noopener noreferrer"` 且只允许 `http(s)`/`mailto`。

## 代码与文本预览

`JsonEditor` 是只读查看器，内容来自产物、事件与工具调用详情（视为不可信文本，只做展示）。Monaco（`monaco-editor`）打包在本地，放在按需加载的独立分片里（`src/components/MonacoViewer.tsx`），首次打开预览时才下载；只注册实际用到的语言分词，JSON 的语法校验与编辑器基础服务在 Worker 里按需启动。内网离线环境不需要任何外网访问。

## 会话搜索

控制台的标题搜索由控制面完成（`GET /v1/sessions?q=<关键字>`，对标题做大小写不敏感的包含匹配），分页信息准确。
