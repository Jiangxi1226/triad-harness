# ADR-002 PostgreSQL 作为唯一状态源

- 状态：已采纳
- 日期：2026-12-03

## 背景

平台需要多用户、可审计、可隔离。Windows 开发机没有 Redis，而 agent 任务是长耗时、低并发，吞吐不是瓶颈。进程重启不丢状态，靠数据库协调。

## 决策

所有持久状态放在一个 PostgreSQL 16 库里，不引入其他有状态中间件：

| 状态 | 落点 |
|---|---|
| 租户、用户、成员关系、工作区、会话、运行、审批、产物、上传文件 | 业务表（`models.py`） |
| 任务队列与 Worker 心跳 | procrastinate 自建表 `procrastinate_*` |
| 运行事件流 | `run_events`，按月分区，只追加；序号由 `run_counters` 原子自增分配 |
| 模型配置 | `model_profiles`，密钥加密保存 |
| 角色权限 | 代码里的静态表 `rbac.ROLE_POLICIES`，不落库 |
| 审计 | `audit_log`，只追加，不串链 |
| 预算与用量 | `budgets`、`usage_records` |

配套约束：

1. 两个数据库账号。运行账号 `agent_app` 非超级用户、`NOBYPASSRLS`，受行级安全约束；迁移账号是表所有者，负责结构变更、跨租户读取与巡检。
2. 带 `tenant_id` 的表启用行级安全，策略名 `tenant_isolation`，依据会话变量 `app.tenant_id`。API 在认证后把租户绑定到请求上下文，此后每个事务开始时写入该变量（`db.tenant_scope`）。
3. 事件流用 `pg_notify('run_events', ...)` 唤醒 SSE 订阅者，轮询 2 秒兜底。
4. 角色权限直接查表：`permitted(memberships, obj, act, workspace_id)` 用预编译的正则匹配四个内置角色（admin、approver、member、viewer）；限定到单个工作区的成员关系，只在资源属于该工作区时参与判断。`/v1/auth/me` 把同一张表以 `"<对象>:<动作>"` 的形式下发给前端。
5. 审计写入是纯插入：不取咨询锁、不计算前序哈希。记录只追加、不清理，也不再提供防篡改校验。
6. 结构变更统一走 Alembic（`packages/core/agentplatform/migrations/`），由 `python -m apps.api db-setup` 幂等执行。

## 备选方案与放弃原因

| 备选 | 放弃原因 |
|---|---|
| Redis + arq 承载队列 | 无官方 Windows 版本；多一个中间件与一份状态 |
| SQLite | 单写者，无法支撑多副本与 LISTEN/NOTIFY |
| Kafka / 事件总线 | 运维成本与个人应用的规模不匹配；事件流只需单库内顺序读 |
| 每租户独立库 | 个人应用不需要；行级安全已满足隔离 |
| Casbin 策略引擎（`casbin_rule` 表） | 四个角色的权限固定，代码内静态表更直接 |
| 审计哈希链 | 审计只需可回放，不需要额外的防篡改证明 |

## 影响

- 正面：一个库覆盖全部业务状态；进程重启、Worker 失联均可恢复；少一个中间件。
- 代价与风险：
  - 数据库是单点，而且没有备份工具：`.runtime/pgdata`（dev 档）或 Compose 数据卷损坏后数据不可恢复，重要数据请定期导出。
  - 迁移账号绕过行级安全，API、Worker、网关、迁移任务都持有它；代码缺陷可能跨租户读写，依赖评审与测试把关。
  - 连接数有上限：每个引擎的连接数最多为池大小的两倍，不能超过 `max_connections`。
  - 审计日志不能证明自己未被改动。

## 关联代码

- `packages/core/agentplatform/models.py`、`db.py`、`repo.py`
- `packages/core/agentplatform/migrations/versions/0001_initial.py`（表结构与行级安全策略）、`0002_run_counters.py`、`0010_personal_scope.py`
- `packages/core/agentplatform/audit.py`、`queue.py`、`rbac.py`
- `apps/api/cli.py`：`db_setup`
- `apps/api/deps.py`：`require_user` 绑定租户、`authorize`
- `tools/provision.py`、`deploy/docker/postgres-init.sh`：运行账号创建
