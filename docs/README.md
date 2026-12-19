# Triad 开发文档

Triad 是一个个人的 Web 端 Agent Harness 工作台，Windows、Linux 与 WSL 都能原生运行。本文档面向开发与实现，以代码为准；产品功能与快速开始见根目录 [README.md](../README.md)。

## 架构文档

| 文档 | 内容 |
|---|---|
| [ADR-001 控制面与执行面分离](adr/ADR-001-控制面与执行面分离.md) | API 只入队、Worker 执行，靠 PostgreSQL 队列解耦 |
| [ADR-002 PostgreSQL 作为唯一状态源](adr/ADR-002-PostgreSQL作为唯一状态源.md) | 业务数据、队列、事件流、用量全部落库；权限是代码里的静态角色表 |
| [ADR-003 沙箱两档后端](adr/ADR-003-沙箱两档后端.md) | local / docker 两档的取舍与约束 |
| [ADR-004 跨平台支持范围与验收定义](adr/ADR-004-跨平台支持范围与验收定义.md) | Windows 与 Linux 各支持到哪一档、"跑通"如何判定 |
| [ADR-005 事件溯源作为核心抽象](adr/ADR-005-事件溯源作为核心抽象.md) | 统一事件流支撑审计、回放、流式渲染、成本归因 |
| [ADR-006 对象存储采用 S3 协议](adr/ADR-006-对象存储采用S3协议.md) | 产物、快照、会话文件：dev 档存本地目录，single 档走 S3 协议（RustFS） |

## 快速开始（dev 档）

dev 档以本机原生进程运行，不需要 Docker，也不需要管理员权限。沙箱为 local 档，**没有隔离**：agent 命令直接以当前系统账号执行，只用于本机开发与测试。产物与快照存在本地目录 `.runtime/objects`。

### 前置条件

| 项目 | 要求 | 用途 |
|---|---|---|
| Python | 3.12 以上，推荐 3.13 | 全部后端进程 |
| Node.js 与 npm | 建议 22 | 前端开发服务器 |
| 网络 | 首次运行需访问 PyPI 与 Maven Central | 下载 PostgreSQL 16.4 便携包（约 20MB）、安装 Python 依赖 |

### 启动

Windows（PowerShell）：

```powershell
Set-Location <仓库根目录>
.\bootstrap.ps1
```

Linux（bash，含 WSL）：

```bash
cd <仓库根目录>
chmod +x bootstrap.sh
./bootstrap.sh
```

脚本依次完成：创建 `.venv` 并安装依赖 → 启动 PostgreSQL → `db-setup` / `seed` → 启动 mcp-gateway、worker、api、web → 就绪检查。重复执行是安全的。若 Windows 禁止运行脚本，改用 `powershell -ExecutionPolicy Bypass -File .\bootstrap.ps1`。Debian 或 Ubuntu 缺少 venv 模块时，按脚本提示安装 `python3-venv` 后重跑；PostgreSQL 拒绝以 root 运行，请用普通用户执行。

### 登录与模型配置

1. 打开 <http://127.0.0.1:5173>，用 `admin@example.com` / `ChangeMe!2026` 登录。
2. 在「系统管理 → 成员管理」顶部添加模型配置（协议、接口地址、模型 ID、密钥）并设为默认；输入区的「模型」下拉可随时切换。请求直接发往模型接口地址，不经过额外网关。
3. 接口文档：<http://127.0.0.1:8000/v1/docs>；健康检查：<http://127.0.0.1:8000/v1/readyz>。

演示账号（租户 `acme`，口令均为 `ChangeMe!2026`）：

| 账号 | 显示名 | 角色 |
|---|---|---|
| `admin@example.com` | 平台管理员 | admin |
| `approver@example.com` | 审批人 | approver |
| `member@example.com` | 成员 | member |
| `viewer@example.com` | 只读用户 | viewer |

内置场景（`contracts.SCENARIOS`）：

| 场景 id | 名称 | 说明 |
|---|---|---|
| `main` | 任务闭环（todo CLI） | 产物可下载，哈希可复算 |
| `approval` | 敏感操作先确认 | 四种人工介入动作：批准、修改后执行、拒绝、回复并继续 |
| `office_budget` / `office_clean` / `office_pptx` | 办公任务 | 产物由办公校验工具核对 |
| `office_folder` | 文件整理归档 | 按整理前的哈希基线核对没有丢文件 |
| `tools_probe` | 企业工具（CRM 查询） | 调用经 MCP 网关 |
| `chat` | 多轮对话 | 会话上下文延续 |

成员管理只支持本地账号：「系统管理 → 成员管理」里添加成员，账号不存在时会创建新账号并必须填初始密码；账号已存在时直接加入组织。自动化页面可以按 cron 定时触发，也可以开启 Webhook，让外部系统用带令牌的地址触发一次运行。

### 使用习惯

- **会话列表**：点左上角「多选」或按住 Ctrl 点会话进入多选；Shift 连选，Esc 退出。选中后可批量归档、恢复、删除。「已归档的会话」固定在列表底部。
- **左侧菜单**：点菜单最上面的按钮在窄栏（仅图标）与宽栏之间切换；导航区可独立滚动，底部设置与账号入口始终可见。
- **费用与用量**：token 与费用支持按日 / 周 / 月切换；模型统计为横向条形排名，可多选要看的模型。
- **导入文件**：拖到对话区任意位置或直接粘贴，发送前可移除待导入文件。
- **对话里的每一轮**：按「提问 → 执行过程 → 回答」排列，「执行过程」默认折叠，工具调用、过程说明、子任务各自可展开。
- **产出文件**：会话头部「文件」入口与详情面板「文件」标签列出该会话现存文件，并标明最近一次新增或更新的轮次。
- **按账号隔离**：每个账号默认只看到自己的会话、运行、产出、用量和工具调用记录；管理员可切到「全部成员」。审批待办对所有审批人和管理员共享。

### 验证命令

| 目的 | Windows | Linux |
|---|---|---|
| 依赖就绪检查 | `.\.venv\Scripts\python.exe -m apps.api check` | `.venv/bin/python -m apps.api check` |
| 进程状态 | `.\.venv\Scripts\python.exe tools\services.py status` | `.venv/bin/python tools\services.py status` |
| 端到端测试 | `.\bootstrap.ps1 -E2E` | `./bootstrap.sh --e2e` |
| 单元测试 | `.\.venv\Scripts\python.exe -m pytest tests\unit -q` | `.venv/bin/python -m pytest tests/unit -q` |
| 沙箱自检 | `.\.venv\Scripts\python.exe -m tools.sandbox_check` | `.venv/bin/python -m tools.sandbox_check` |
| 直接驱动执行器 | `.\.venv\Scripts\python.exe tools\dev_flow.py --scenario approval --decision approve` | `.venv/bin/python tools/dev_flow.py --scenario approval --decision approve` |

### 停止与清理

| 目的 | Windows | Linux |
|---|---|---|
| 停止服务进程，保留数据库与对象目录 | `.\bootstrap.ps1 -Down` | `./bootstrap.sh --down` |
| 同时停止 PostgreSQL | `.\bootstrap.ps1 -Stop` | `./bootstrap.sh --stop` |
| 重建虚拟环境并重装依赖 | `.\bootstrap.ps1 -Fresh` | `./bootstrap.sh --fresh` |
| 不启动前端 | `.\bootstrap.ps1 -NoWeb` | `./bootstrap.sh --no-web` |

## 目录地图

| 路径 | 内容 |
|---|---|
| `apps/api/` | 控制面：`main.py`（中间件）、`routes_*.py`、`cli.py`（db-setup / store-setup / seed / create-tenant / create-user / genkey / check） |
| `apps/web/` | 前端：工作台与 Harness 各模块页面，见 [apps/web/README.md](../apps/web/README.md) |
| `apps/worker/` | 执行面：`executor.py`（运行生命周期）、`sandbox.py`（两档后端）、`adapters.py`（OpenHands 运行时适配）、`tasks.py`（队列任务与巡检）、`tools.py`（工具审计、MCP 客户端） |
| `packages/core/agentplatform/` | 共享核心：`config.py`、`contracts.py`、`models.py`、`db.py`（行级安全）、`audit.py`、`rbac.py`（静态角色表）、`security.py`、`secrets.py`（模型密钥加密）、`redact.py`（凭据遮蔽）、`gwauth.py`、`queue.py`、`storage.py`、`blueprint.py`、`harness.py`、`migrations/` |
| `services/mcp-gateway/` | MCP 工具网关：工具注册、鉴权、授权范围、截断、审计 |
| `skills/` | 内置技能包（`SKILL.md` 与资源） |
| `deploy/` | 单机档：`compose-single.yml`、`compose-up.sh`、`.env.example`、`docker/` |
| `tools/` | `provision.py`（PostgreSQL 置备）、`services.py`（进程管理）、`digest_report.py`、`sandbox_check.py`（沙箱自检）、`dev_flow.py`、`real_model_smoke.py` |
| `tests/` | `unit/`、`e2e/` |
| `agent-arena/` | 执行层公共模块：OpenHands 运行时封装、办公工具与场景定义，被 Worker 复用 |
| `.runtime/` | 运行期数据，已被 Git 忽略：`pg`、`pgdata`、`objects`（产物与快照）、`dl`、`workspaces`、`logs`、`run`、`secret.key` |

## 端口速查

| 服务 | dev | single | 备注 |
|---|---|---|---|
| PostgreSQL | 5432 | 5432（容器内） | 库 `agent_platform` |
| 对象存储 | 无（本地目录 `.runtime/objects`） | 9000（容器内） | single 档为 RustFS |
| 控制面 API | 8000（仅回环） | 8000（仅回环，`API_PORT`） | `/v1/healthz`、`/v1/readyz`；`/v1/docs` 与 `/openapi.json` 只在 dev 档或设置 `PLATFORM_API_DOCS_ENABLED=true` 时开放 |
| Web | 5173 | 8080 | single 档由 nginx 同源反代 `/v1` |
| MCP 网关 | 8810 | 8810（容器内） | `/office/mcp`、`/corp/mcp`、`/healthz` |
| Worker 探活 | 9101 | 9101（容器内） | `/healthz` |

## 单机档部署

```bash
cd deploy
cp .env.example .env
# 修改其中的口令与 PLATFORM_WORKSPACE_DIR
./compose-up.sh            # 构建并启动
./compose-up.sh --test     # 在容器里跑端到端测试
./compose-up.sh --down     # 停止
```

所有 `PLATFORM_*` 配置集中在 `packages/core/agentplatform/config.py` 的 `Settings`，读取 `.env` 与 `.env.<profile>`；`.env.example` 与 `deploy/.env.example` 是两档的示例。
