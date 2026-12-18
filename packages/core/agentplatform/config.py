"""两档运行配置（dev / single）。

同一个 ``Settings`` 类覆盖两档，差异只来自环境变量与 ``.env.<profile>`` 文件：
``PLATFORM_PROFILE`` 选择档位，所有变量带 ``PLATFORM_`` 前缀。
dev 档带一套开箱可用的本机默认值；single 档的敏感项必须显式提供。
"""

from __future__ import annotations

import json
import os
import secrets
from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .contracts import APPROVAL_POLICIES, SANDBOX_MODES

REPO_ROOT = Path(__file__).resolve().parents[3]
"""packages/core/agentplatform/config.py -> 仓库根目录。"""

RUNTIME_DIR = REPO_ROOT / ".runtime"

class Profile(str, Enum):
    dev = "dev"
    single = "single"


class ObjectStoreBackend(str, Enum):
    s3 = "s3"
    fs = "fs"


class SandboxBackend(str, Enum):
    local = "local"
    docker = "docker"


def current_profile() -> str:
    return os.environ.get("PLATFORM_PROFILE", Profile.dev.value)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", f".env.{current_profile()}"),
        env_prefix="PLATFORM_",
        extra="ignore",
        case_sensitive=False,
    )

    profile: Profile = Field(default_factory=lambda: Profile(current_profile()))
    app_name: str = "agent-platform"

    # ---- 数据库：运行账号（受行级安全约束）与迁移账号（表所有者）
    database_url: str = "postgresql+psycopg://agent_app:agent_app@127.0.0.1:5432/agent_platform"
    database_admin_url: str = "postgresql+psycopg://postgres:postgres@127.0.0.1:5432/agent_platform"
    db_pool_size: int = 8

    # ---- 对象存储：fs 存本地目录（PLATFORM_FS_ROOT）；s3 走 S3 协议（RustFS / MinIO / 云厂商），single 档使用
    object_store_backend: ObjectStoreBackend = ObjectStoreBackend.fs
    s3_endpoint: str = "http://127.0.0.1:9000"
    s3_region: str = "us-east-1"
    s3_access_key: str = "agentplat"
    s3_secret_key: str = "agentplat-secret"
    s3_bucket: str = "agent-platform"
    fs_root: Path = RUNTIME_DIR / "objects"

    # ---- 认证
    auth_secret_key: str = ""
    # 模型配置里的密钥落库前的加密密钥：base64 编码的 32 字节。留空时由签名密钥派生
    secret_encryption_key: str = ""
    auth_cookie_name: str = "platform_session"
    auth_cookie_secure: bool | None = None  # 留空：single 档加密，dev 档不加
    auth_session_ttl_minutes: int = 480
    # 可信反向代理的层数。大于 0 时取 X-Forwarded-For 里倒数第 N 个地址作为客户端 IP；
    # 控制面直接对外时保持 0，否则任何客户端都能伪造该头
    trusted_proxy_hops: int = 0
    # 是否开放接口文档（/v1/docs 与 /openapi.json）：留空时仅 dev 档开放
    api_docs_enabled: bool | None = None
    allowed_origins_raw: str = "http://localhost:5173,http://127.0.0.1:5173"

    # ---- 运行时与沙箱
    workspace_root: Path = RUNTIME_DIR / "workspaces"
    sandbox_backend: SandboxBackend = SandboxBackend.local
    # Linux 命令沙箱：read-only / workspace-write / danger-full-access；需要 bubblewrap
    sandbox_mode: str = "danger-full-access"
    sandbox_network_access: bool = False
    # 审批策略：untrusted / on-request / never
    approval_policy: str = "on-request"
    # 运行可只读访问的额外目录根（os.pathsep 分隔）；留空表示只允许工作区
    add_dir_roots_raw: str = Field(
        "", validation_alias=AliasChoices("PLATFORM_ADD_DIR_ROOTS", "PLATFORM_ADD_DIR_ROOTS_RAW", "add_dir_roots_raw"),
    )
    # 运行结束后允许把新增/修改的产物导出到的目录根（os.pathsep 分隔）；留空表示不开放导出
    output_roots_raw: str = Field(
        "", validation_alias=AliasChoices("PLATFORM_OUTPUT_ROOTS", "PLATFORM_OUTPUT_ROOTS_RAW", "output_roots_raw"),
    )
    # 联网搜索：默认关闭，按运行开启；provider 支持 duckduckgo / tavily / serper / searxng
    web_search_enabled: bool = False
    web_search_provider: str = "duckduckgo"
    web_search_api_key: str = ""
    searxng_url: str = "http://127.0.0.1:8888"
    # 留空表示使用 SearXNG 服务端默认引擎；指定时只查列出的引擎（逗号分隔）
    searxng_engines: str = ""
    sandbox_image: str = "agent-platform-sandbox:latest"
    sandbox_memory_mb: int = 512
    sandbox_cpus: float = 1.0
    sandbox_pids_limit: int = 128

    # ---- 模型
    litellm_base_url: str = ""
    litellm_api_key: str = ""  # 平台级模型密钥；运行选用了自带密钥的模型配置时以该配置为准
    llm_model: str = "deepseek-chat"
    # Swarm model_policy=cheap / strong 时子代理使用的模型；留空回退主模型
    subagent_model_cheap: str = ""
    subagent_model_strong: str = ""
    # 开发档与端到端测试使用的本地脚本化 Mock 模型端口
    mock_llm_port: int = 8899
    # 让支持思考的模型返回真实 reasoning_content / thinking 块（通义千问走 enable_thinking）
    llm_thinking_enabled: bool = True
    # Anthropic 协议端点默认不传 thinking（部分代理不支持）；确认支持时再打开
    llm_anthropic_thinking: bool = False
    # 模型请求失败后的自动重试次数。0 表示不重试：失败直接落成运行错误，由用户决定是否重发
    llm_max_retries: int = Field(0, ge=0, le=10)
    # 每 100 万 token 的单价（人民币 / 元）。接入平台默认模型时显式配置，否则成本按 0 计
    price_input_per_1m: float | None = None
    price_output_per_1m: float | None = None

    # ---- 执行边界（预算与停止条件）
    max_run_seconds: int = 1800
    # 办公任务只给一份总预算，含平台验收续跑；避免单任务无限修。
    office_max_run_seconds: int = Field(2400, ge=300, le=7200)
    max_tool_calls_per_run: int = 200
    approval_timeout_seconds: int = 86400
    default_monthly_budget_usd: float = 50.0
    workspace_retention_hours: int = 24
    max_upload_mb: int = 512

    # ---- 办公交付验收：结束前跑只读校验；失败项连续无改善会提前停止，这里只是防失控上限
    acceptance_enabled: bool = True
    acceptance_rounds: int = Field(2, ge=0, le=20)
    acceptance_strict: bool = False
    fake_done_guard: bool = True

    # ---- 运行时优化开关：可单独回滚
    # OpenHands 单次 LLM 请求超时（秒）；120 秒会截断长文档生成
    oh_llm_timeout_seconds: int = Field(300, ge=30, le=900)
    # 办公硬约束提示（office_playbook）：关闭后回到无规则对齐的基线
    office_playbook_enabled: bool = True
    oh_agent_skills: bool = True
    oh_condenser_enabled: bool = True
    # 触发阈值贴近 SDK 默认（max_size=240），过低会导致频繁压缩、反复重规划
    oh_condenser_max_size: int = Field(240, ge=20, le=2000)
    oh_condenser_max_tokens: int = Field(120_000, ge=10_000, le=1_000_000)
    oh_stuck_detection: bool = True
    oh_critic_enabled: bool = True
    # critic 深度绑定：每次成稿动作给质量快照，finish 后最多再自迭代 3 次。
    oh_critic_max_iterations: int = Field(3, ge=1, le=5)
    oh_critic_threshold: float = Field(0.5, ge=0.0, le=1.0)

    # ---- 并发配额：限制同时进行的模型请求/运行时进程，429 后全局冷却
    model_quota_enabled: bool = True
    model_max_concurrency: int = Field(4, ge=1, le=64)
    model_quota_cooldown_seconds: float = Field(15.0, ge=0.0, le=300.0)
    model_quota_max_cooldown_seconds: float = Field(120.0, ge=0.0, le=600.0)
    # 429 后按全局冷却重试同一模型请求的最大次数（含首次）
    model_quota_retries: int = Field(6, ge=1, le=12)

    # ---- 办公与企业工具服务端口
    arena_path: Path = REPO_ROOT / "agent-arena"
    office_mcp_port: int = 8806
    corp_mcp_port: int = 8807
    corp_http_port: int = 8808

    # ---- MCP 网关：Worker 代表某次运行、带短期令牌访问办公、企业与代码工作流工具
    mcp_gateway_url: str = "http://127.0.0.1:8810"
    mcp_gateway_host: str = "127.0.0.1"
    mcp_gateway_port: int = 8810
    mcp_upstreams_raw: str = ""  # JSON：{"office": {...}, "corp": {...}, "harness": {...}, "finance": {...}}；留空时用内置替身
    mcp_tool_timeout_seconds: int = 30
    # 测试命令可能跑很久：harness 组单独放宽超时，避免网关在 30 秒时中止
    mcp_harness_timeout_seconds: int = 900
    # 联网搜索与网页抓取可能较慢，单独放宽超时
    mcp_web_timeout_seconds: int = 60
    # 金融数据查询（远程天罡服务）可能较慢，单独放宽超时
    mcp_finance_timeout_seconds: int = 120
    mcp_max_result_bytes: int = 65_536

    # ---- Worker 探活端口（0 表示关闭）
    worker_liveness_port: int = 9101

    # ---- 执行器
    worker_concurrency: int = 2

    # ---- 数据保留（0 表示永久保留）。审计记录与工具调用记录不在清理范围内
    snapshot_retention_days: int = 30  # 会话工作区快照
    artifact_retention_days: int = 180  # 运行产物
    event_retention_months: int = 12  # 运行事件（按月分区）

    # ---- 服务端口
    api_port: int = 8000
    web_port: int = 5173

    @property
    def allowed_origins(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins_raw.split(",") if o.strip()]

    @property
    def add_dir_roots(self) -> list[Path]:
        """运行可只读访问的额外目录根：环境变量按 os.pathsep 分隔。"""
        return [Path(item).expanduser().resolve() for item in self.add_dir_roots_raw.split(os.pathsep) if item.strip()]

    @property
    def output_roots(self) -> list[Path]:
        """运行结束后允许导出产物的目录根：环境变量按 os.pathsep 分隔。"""
        return [Path(item).expanduser().resolve() for item in self.output_roots_raw.split(os.pathsep) if item.strip()]

    @property
    def input_price(self) -> float:
        """输入 token 的有效单价；未配置时按 0 计。"""
        return self.price_input_per_1m or 0.0

    @property
    def output_price(self) -> float:
        return self.price_output_per_1m or 0.0

    @property
    def runtime_root(self) -> Path:
        return RUNTIME_DIR

    @property
    def cookie_secure(self) -> bool:
        if self.auth_cookie_secure is not None:
            return self.auth_cookie_secure
        return self.profile == Profile.single

    @property
    def docs_enabled(self) -> bool:
        if self.api_docs_enabled is not None:
            return self.api_docs_enabled
        return self.profile == Profile.dev

    @property
    def mcp_upstreams(self) -> dict[str, dict[str, Any]]:
        """MCP 网关的真实上游；键为工具组（office / corp / harness），值为 url 与可选 headers。"""
        raw = self.mcp_upstreams_raw.strip()
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError("PLATFORM_MCP_UPSTREAMS_RAW 必须是 JSON 对象") from exc
        if not isinstance(data, dict):
            raise ValueError("PLATFORM_MCP_UPSTREAMS_RAW 必须是 JSON 对象")
        return {str(k): dict(v) for k, v in data.items()}

    def psycopg_dsn(self, admin: bool = False) -> str:
        """procrastinate / psycopg 直连用的 DSN（去掉 SQLAlchemy 的驱动后缀）。"""
        url = self.database_admin_url if admin else self.database_url
        return url.replace("postgresql+psycopg://", "postgresql://", 1)

    def resolve_secret_key(self) -> str:
        """签名密钥：优先取配置；dev 档缺省时在 .runtime 下生成并持久化。"""
        if self.auth_secret_key:
            return self.auth_secret_key
        RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        key_file = RUNTIME_DIR / "secret.key"
        if key_file.is_file():
            return key_file.read_text(encoding="utf-8").strip()
        key = secrets.token_hex(32)
        key_file.write_text(key, encoding="utf-8")
        return key

    @field_validator("price_input_per_1m", "price_output_per_1m", mode="before")
    @classmethod
    def _blank_price_is_none(cls, value: Any) -> Any:
        """环境变量留空（例如 compose 里的 ${VAR:-}）视为未配置。"""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def _guard_profiles(self) -> "Settings":
        if self.profile == Profile.single and self.sandbox_backend == SandboxBackend.local:
            raise ValueError("single 档禁止 local 沙箱，请配置 PLATFORM_SANDBOX_BACKEND=docker")
        if self.sandbox_mode not in SANDBOX_MODES:
            raise ValueError(f"PLATFORM_SANDBOX_MODE 必须是 {', '.join(SANDBOX_MODES)} 之一")
        if self.approval_policy not in APPROVAL_POLICIES:
            raise ValueError(f"PLATFORM_APPROVAL_POLICY 必须是 {', '.join(APPROVAL_POLICIES)} 之一")
        if self.litellm_base_url and (self.price_input_per_1m is None or self.price_output_per_1m is None):
            raise ValueError("接入平台默认模型必须配置两项单价：PLATFORM_PRICE_INPUT_PER_1M / PLATFORM_PRICE_OUTPUT_PER_1M，否则预算与硬停不生效")
        if self.price_input_per_1m is not None and self.price_input_per_1m < 0:
            raise ValueError("PLATFORM_PRICE_INPUT_PER_1M 不能为负")
        if self.price_output_per_1m is not None and self.price_output_per_1m < 0:
            raise ValueError("PLATFORM_PRICE_OUTPUT_PER_1M 不能为负")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
