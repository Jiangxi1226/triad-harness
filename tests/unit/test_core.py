"""核心包单元测试：不需要任何外部服务。"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import io
import zipfile
from pathlib import Path

import jsonschema
import mcp.types as mt
import pytest
from fastmcp.tools import ToolResult

from agentplatform import contracts
from agentplatform.config import Profile, SandboxBackend, Settings
from agentplatform.gwauth import issue_tool_token, verify_tool_token
from agentplatform.rbac import permitted
from agentplatform.security import consteq, hash_password, issue_token, parse_token, verify_password
from agentplatform.storage import (
    FsStore, diff_entries, dir_digest, file_hashes, file_sha256, guess_type, sha256_bytes, unzip_bytes, zip_directory,
)

ROOT = Path(__file__).resolve().parents[2]


def load_module(name: str, relative: str):
    """按路径加载模块（目录名带连字符，不能作为包名导入）。"""
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------- 凭证


SECRET = "unit-secret-0123456789abcdef0123456789abcdef"


def test_tool_token_roundtrip_and_rejection() -> None:
    class FakeSettings:
        def resolve_secret_key(self) -> str:
            return SECRET

    token = issue_tool_token(FakeSettings(), tenant_id="t1", run_id="r1")
    claims = verify_tool_token(SECRET, token)
    assert claims["typ"] == "tool" and claims["tid"] == "t1" and claims["scp"] == [
        "office", "corp", "harness", "web", "visual", "interaction", "finance"]
    assert verify_tool_token("other-secret-0123456789abcdef0123456789", token) is None
    assert verify_tool_token(SECRET, None) is None
    session_token = issue_token(SECRET, user_id="u1", tenant_id="t1", ttl_minutes=1)
    assert verify_tool_token(SECRET, session_token) is None  # 会话令牌不能冒充工具令牌
    assert parse_token(SECRET, session_token)["sub"] == "u1"
    assert parse_token(SECRET, token) is None  # 反过来也不行


def test_password_hash_and_csrf() -> None:
    stored = hash_password("Str0ng-pass!")
    assert verify_password("Str0ng-pass!", stored) and not verify_password("wrong", stored)
    assert verify_password("x", None) is False and verify_password("x", "garbage") is False
    with pytest.raises(ValueError):
        hash_password("short")
    assert consteq("a", "a") and not consteq("a", "b") and not consteq(None, "b")


# ---------------------------------------------------------------- 契约


def test_event_envelope_matches_published_schema() -> None:
    envelope = contracts.event_envelope(7, "message", 1700000000.5, agent="main", body="你好", usage={"tokens": 3})
    assert envelope == {"seq": 7, "kind": "message", "ts": 1700000000.5, "agent": "main", "title": "", "body": "你好",
                        "data": {"usage": {"tokens": 3}}}
    jsonschema.validate(envelope, contracts.EVENT_JSON_SCHEMA)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({**envelope, "kind": "not-a-kind"}, contracts.EVENT_JSON_SCHEMA)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({**envelope, "extra": 1}, contracts.EVENT_JSON_SCHEMA)


def test_error_body_shape() -> None:
    assert contracts.error_body("not_found", "x") == {"error": {"code": "not_found", "message": "x"}}
    body = contracts.error_body("validation_error", "x", request_id="rid", details=["a"])
    assert body["error"]["request_id"] == "rid" and body["error"]["details"] == ["a"]
    assert len(contracts.SCENARIOS) == len(set(contracts.SCENARIOS))
    assert set(contracts.SANDBOX_LABELS) == {"local", "docker"}


# ---------------------------------------------------------------- 存储


def test_zip_is_deterministic_and_rejects_escapes(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / "b").mkdir(parents=True)
    (ws / "a.txt").write_text("甲", encoding="utf-8")
    (ws / "b" / "c.py").write_bytes(b"print(1)\n")
    first, second = zip_directory(ws), zip_directory(ws)
    assert first == second  # 固定时间戳 + 排序：两个平台、两次打包字节一致
    out = tmp_path / "out"
    assert unzip_bytes(first, out) == 2 and (out / "b" / "c.py").read_bytes() == b"print(1)\n"

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../evil.txt", "x")
    with pytest.raises(ValueError):
        unzip_bytes(buf.getvalue(), out)

    digest, entries = dir_digest(ws)
    assert [e["name"] for e in entries] == ["a.txt", "b/c.py"]
    recomputed = hashlib.sha256()
    for entry in entries:
        recomputed.update(f"{entry['name']}\n{entry['sha256']}\n".encode("utf-8"))
    assert digest == recomputed.hexdigest()
    assert guess_type("a.txt") == "text/plain" and guess_type("a.unknownext") == "application/octet-stream"


def test_store_streaming_roundtrip(tmp_path: Path) -> None:
    store = FsStore(tmp_path / "objects")
    source = tmp_path / "big.bin"
    payload = b"x" * (2 * 1024 * 1024 + 7)
    source.write_bytes(payload)
    store.put_file("files/big.bin", source, "application/octet-stream")
    target = tmp_path / "out" / "big.bin"
    store.download_to("files/big.bin", target)
    assert target.read_bytes() == payload
    assert file_sha256(target) == hashlib.sha256(payload).hexdigest()


def test_only_changed_files_are_archived(tmp_path: Path) -> None:
    """每轮只归档新增或更新的文件：没变的不再带，删掉的记在统计里；新会话的第一轮全部算新增。"""
    ws = tmp_path / "ws"
    (ws / "inbox").mkdir(parents=True)
    (ws / "keep.txt").write_text("不变", encoding="utf-8")
    (ws / "edit.txt").write_text("第一版", encoding="utf-8")
    (ws / "gone.txt").write_text("会被删", encoding="utf-8")
    (ws / "inbox" / "upload.txt").write_bytes(b"upload")
    baseline = file_hashes(ws)
    assert set(baseline) == {"keep.txt", "edit.txt", "gone.txt", "inbox/upload.txt"}

    (ws / "edit.txt").write_text("第二版", encoding="utf-8")  # 更新
    (ws / "new.txt").write_text("新建", encoding="utf-8")  # 新增
    (ws / "gone.txt").unlink()  # 删除
    _, entries = dir_digest(ws)
    kept, changes = diff_entries(entries, baseline)
    assert [entry["name"] for entry in kept] == ["edit.txt", "new.txt"]
    assert [entry["change"] for entry in kept] == ["modified", "added"]
    assert changes == {"added": 1, "modified": 1, "unchanged": 2, "deleted": ["gone.txt"]}

    _, first_round = dir_digest(ws)
    kept, changes = diff_entries(first_round, {})
    assert len(kept) == 4 and all(entry["change"] == "added" for entry in kept) and changes["unchanged"] == 0


# ---------------------------------------------------------------- 配置与授权


DATA_KEY = base64.b64encode(b"k" * 32).decode("ascii")


def _settings(**overrides) -> Settings:
    base = {"profile": Profile.single, "sandbox_backend": SandboxBackend.docker,
            "mcp_upstreams_raw": '{"office": {"url": "http://office/mcp"}}',
            "secret_encryption_key": DATA_KEY, "litellm_base_url": "https://api.example.com",
            "price_input_per_1m": 1.0, "price_output_per_1m": 2.0}
    return Settings(_env_file=None, **{**base, **overrides})


def test_profile_guards() -> None:
    with pytest.raises(ValueError, match="单价"):
        _settings(price_input_per_1m=None, price_output_per_1m=None)
    with pytest.raises(ValueError, match="两项单价"):  # 只配一项也不行：另一项会悄悄按 0 计价
        _settings(price_output_per_1m=None)
    with pytest.raises(ValueError, match="不能为负"):
        _settings(price_output_per_1m=-1)
    with pytest.raises(ValueError, match="docker"):
        Settings(_env_file=None, profile=Profile.single, sandbox_backend=SandboxBackend.local)


def test_pricing_defaults() -> None:
    """未配置单价时按 0 计；配置后按实际数值返回。"""
    blank = Settings(_env_file=None, price_input_per_1m=" ", price_output_per_1m="")
    assert blank.input_price == 0.0 and blank.output_price == 0.0
    priced = Settings(_env_file=None, price_input_per_1m=0.1, price_output_per_1m=0)
    assert (priced.input_price, priced.output_price) == (0.1, 0.0)
    assert _settings(price_input_per_1m=3.25).input_price == 3.25


def test_billing_tiers_and_cache_discount() -> None:
    """qwen3.7-flash 按单次输入分档，缓存命中按 20%；qwen4-max 输出 3 倍价。"""
    from agentplatform import billing

    flash = billing.pricing_for_model("qwen3.7-flash")
    # 32K 内 0.2 / 0.8；32K–256K 0.6 / 2.4；256K–1M 1.2 / 4.8
    assert pytest.approx(billing.compute_cost(32_000, 1_000_000, 0, flash)) == 0.0064 + 0.8
    assert pytest.approx(billing.compute_cost(32_001, 0, 0, flash)) == pytest.approx(32_001 / 1_000_000 * 0.6)
    assert pytest.approx(billing.compute_cost(1_000_000, 0, 0, flash)) == 1.2
    # 缓存命中 1.6 万（仍处第一档）：未命中 4 千全价 + 命中 1.6 万按 20%
    assert pytest.approx(billing.compute_cost(20_000, 0, 16_000, flash)) == pytest.approx(
        4_000 / 1_000_000 * 0.2 + 16_000 / 1_000_000 * 0.2 * 0.2)
    # 快照名同样识别
    assert billing.pricing_for_model("qwen3.7-flash-2026-07-15") == flash

    four = billing.pricing_for_model("qwen4-max")
    assert pytest.approx(billing.compute_cost(1_000_000, 1_000_000, 0, four)) == 40.0
    # ACP 单独上报缓存：cache_read > prompt 时总输入为两者之和
    assert pytest.approx(billing.compute_cost(100_000, 0, 400_000, four)) == pytest.approx(1.0 + 0.8)

    # 未收录模型回退固定单价，缓存按全价
    other = billing.pricing_for_model("deepseek-chat", 1.0, 2.0)
    assert pytest.approx(billing.compute_cost(1_000_000, 1_000_000, 500_000, other)) == 3.0


def test_model_profile_prices_and_pricing_rule() -> None:
    """已收录模型按目录价展示并带阶梯规则；其余模型仍按倍率折算。"""
    from types import SimpleNamespace

    from agentplatform import model_profiles

    def row(model: str, factor: float) -> SimpleNamespace:
        return SimpleNamespace(
            id="m1", name=model, protocol="openai", base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
            model=model, api_key_encrypted="", price_input_per_1m=0, price_output_per_1m=0, price_factor=factor,
        )

    flash = row("qwen3.7-flash", 0.08)
    assert model_profiles.derive_prices(flash) == (0.2, 0.8)
    assert model_profiles.derive_prices(row("qwen4-max", 4.17)) == (10.0, 30.0)
    assert model_profiles.derive_prices(row("qwen-plus", 0.33)) == (round(2.4 * 0.33, 6), round(2.4 * 0.33 * 4, 6))


def test_model_profile_normalizes_group() -> None:
    """模型配置的分组：去空格、留空归未分组、超过 100 字拒绝。"""
    from agentplatform import model_profiles

    body = {"name": "通义千问 Plus", "protocol": "openai", "base_url": "dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus"}
    assert model_profiles.normalize({**body, "group_name": "  百炼 · 默认业务空间 "}, creating=True)["group_name"] == "百炼 · 默认业务空间"
    assert model_profiles.normalize({**body, "group_name": "   "}, creating=True)["group_name"] is None
    assert model_profiles.normalize(body, creating=True)["base_url"] == "https://dashscope.aliyuncs.com/compatible-mode/v1"
    assert model_profiles.normalize({"group_name": "百炼 · AITO"}, creating=False) == {"group_name": "百炼 · AITO"}
    with pytest.raises(ValueError, match="分组"):
        model_profiles.normalize({**body, "group_name": "长" * 101}, creating=True)


def test_secret_encryption_roundtrip_and_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    from agentplatform import secrets

    other_key = base64.b64encode(b"o" * 32).decode("ascii")

    def use(auth_secret: str, key: str = "") -> None:
        settings = Settings(_env_file=None, auth_secret_key=auth_secret, secret_encryption_key=key)
        monkeypatch.setattr("agentplatform.config.get_settings", lambda: settings)

    use("", DATA_KEY)
    token = secrets.encrypt_secret("sk-tenant-123")
    assert token.startswith("v1.") and "sk-tenant" not in token
    assert secrets.decrypt_secret(token) == "sk-tenant-123"
    assert secrets.encrypt_secret("sk-tenant-123") != token  # 随机 nonce，同一明文密文不同
    version, nonce_b64, ciphertext_b64 = token.split(".")
    flipped = ("A" if ciphertext_b64[0] != "A" else "B") + ciphertext_b64[1:]
    with pytest.raises(secrets.SecretError):  # 密文被篡改
        secrets.decrypt_secret(f"{version}.{nonce_b64}.{flipped}")
    with pytest.raises(secrets.SecretError):
        secrets.decrypt_secret("v2.a.b")
    use("", other_key)
    with pytest.raises(secrets.SecretError):  # 数据密钥被更换后旧密文无法解密
        secrets.decrypt_secret(token)
    use("signing-secret-1")  # 未配置数据密钥：由签名密钥派生
    derived = secrets.encrypt_secret("x")
    use("signing-secret-1")
    assert secrets.decrypt_secret(derived) == "x"
    use("signing-secret-2")
    with pytest.raises(secrets.SecretError):
        secrets.decrypt_secret(derived)
    use("", "not-base64!!")
    with pytest.raises(secrets.SecretError):
        secrets.encrypt_secret("x")
    assert len(base64.b64decode(secrets.generate_data_key())) == 32


def test_platform_llm_config_uses_platform_key() -> None:
    """未选用模型配置时，OpenHands 的出口参数取平台级配置。"""
    from apps.worker.adapters import LlmConfig

    settings = Settings(_env_file=None, litellm_base_url="https://api.example.com/anthropic",
                        litellm_api_key="sk-platform", llm_model="deepseek-flash", price_input_per_1m=1, price_output_per_1m=2)
    llm = LlmConfig(settings)
    assert llm.openhands_params() == ("anthropic/deepseek-flash", "https://api.example.com/anthropic", "sk-platform")
    assert llm.model_name() == "deepseek-flash"


def test_upstreams_parsing() -> None:
    def parse(raw: str) -> dict:
        return Settings(_env_file=None, mcp_upstreams_raw=raw).mcp_upstreams

    assert parse('{"office": {"url": "http://office/mcp"}, "corp": {"url": "http://corp/mcp", "headers": {"X-A": "1"}}}') == {
        "office": {"url": "http://office/mcp"}, "corp": {"url": "http://corp/mcp", "headers": {"X-A": "1"}}}
    assert parse("  ") == {}
    with pytest.raises(ValueError):
        parse("[]")
    with pytest.raises(ValueError):
        parse("not json")


def test_role_matrix() -> None:
    """角色 → 权限的授权矩阵，直接查内置角色表。"""

    def can(role: str, obj: str, act: str, ws: str | None = None) -> bool:
        return permitted([{"role": role, "tenant_id": "t1", "workspace_id": None}], obj, act, ws)

    assert can("admin", "anything", "manage") and can("admin", "members", "manage")
    assert can("member", "runs", "create") and not can("member", "approvals", "decide") and not can("member", "audit", "read")
    assert can("approver", "approvals", "decide") and can("approver", "audit", "read") and not can("approver", "audit", "verify")
    assert not can("approver", "members", "read")
    assert can("viewer", "runs", "read") and can("viewer", "artifacts", "download")
    assert not can("viewer", "runs", "create") and not can("viewer", "sessions", "upload")
    assert not permitted([], "runs", "read")  # 没有成员关系的用户什么都不能做

    # 限定到单个工作区的成员关系：只在本工作区的资源上生效
    scoped = [{"role": "member", "tenant_id": "t1", "workspace_id": "ws-1"}]
    assert permitted(scoped, "runs", "read", "ws-1")
    assert not permitted(scoped, "runs", "read", "ws-2") and not permitted(scoped, "runs", "read")


# ---------------------------------------------------------------- 一致性验收


def test_digest_report_compare() -> None:
    report = load_module("digest_report", "tools/digest_report.py")
    left = {"artifacts": {"a.py": "1", "b.py": "2"}, "event_sequence": [[1, "status", "main"], [2, "message", "main"]], "status": "done"}
    assert report.compare(left, dict(left)) == []
    right = {**left, "artifacts": {"a.py": "1", "b.py": "3", "c.py": "4"}}
    assert "产物不一致" in report.compare(left, right)[0]
    right = {**left, "artifacts": {"a.py": "1", "b.py": "3"}}
    assert "产物哈希不一致" in report.compare(left, right)[0] and report.compare(left, right, ignore_hashes=True) == []
    # 原始哈希不同但只是换行符不同（Windows 的 CRLF 与 Linux 的 LF）：不算差异
    crlf = {**left, "text_hashes": {"b.py": "lf"}}
    lf = {**crlf, "artifacts": {"a.py": "1", "b.py": "3"}}
    assert report.compare(crlf, lf) == [] and report.newline_only_diffs(crlf, lf) == ["b.py"]
    assert report.text_hash(b"a\r\nb\r\n") == report.text_hash(b"a\nb\n") and report.text_hash(b"ok\0\1") is None
    right = {**left, "event_sequence": [[1, "status", "main"], [2, "error", "main"]]}
    assert "首个差异在第 2 条" in report.compare(left, right)[0]
    right = {**left, "status": "error"}
    assert "运行状态不一致" in report.compare(left, right)[0]


# ---------------------------------------------------------------- 执行器与网关


def test_rel_normalizes_workspace_paths(tmp_path: Path) -> None:
    from apps.worker.sandbox import _rel

    root = (tmp_path / "ws").resolve()
    root.mkdir()
    assert _rel(str(root / "a" / "b.txt"), root) == "a/b.txt" and _rel("a/b.txt", root) == "a/b.txt" and _rel(str(root), root) == "."


def test_local_only_runtimes_follow_sandbox() -> None:
    from agentplatform.contracts import LOCAL_ONLY_RUNTIMES, RUNTIMES, runtimes_for

    assert list(RUNTIMES) == ["openhands"]
    assert runtimes_for("local") == ["openhands"]
    assert runtimes_for("docker") == ["openhands"]
    assert set(LOCAL_ONLY_RUNTIMES) <= set(RUNTIMES)


def test_tool_args_are_redacted() -> None:
    from agentplatform.redact import redact

    assert redact({"customer_id": "C001", "api_key": "k", "Authorization": "Bearer x", "password": "p"}) == {
        "customer_id": "C001", "api_key": "***", "Authorization": "***", "password": "***"}
    # 嵌套结构递归处理；键名不含敏感词、但值里长得像凭据的片段同样被替换
    out = redact({
        "note": "use Bearer abc.DEF-123 afterwards",
        "dsn": "postgresql+psycopg://app:s3cret@db:5432/x",
        "nested": {"idempotency_key": "k-1", "SECRET_TOKEN": "x", "list": ["sk-abcdefghijklmnop", 42, None]},
        "jwt": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl",
        "aws": "AKIAIOSFODNN7EXAMPLE",
        "customer_id": "C001",
    })
    assert out == {
        "note": "use *** afterwards",
        "dsn": "postgresql+psycopg***db:5432/x",
        "nested": {"idempotency_key": "k-1", "SECRET_TOKEN": "***", "list": ["***", 42, None]},
        "jwt": "***", "aws": "***", "customer_id": "C001",
    }
    # 只遮蔽凭据：手机号、邮箱这类个人信息的文本原样保留
    from agentplatform.redact import redact_text

    assert redact_text("联系 13800138000，邮箱 zhang.san@example.com，密钥 sk-abcdefghijklmnop") == (
        "联系 13800138000，邮箱 zhang.san@example.com，密钥 ***"
    )


def test_docs_are_only_open_in_dev_by_default() -> None:
    assert Settings(_env_file=None).docs_enabled is True
    assert _settings().docs_enabled is False
    assert _settings(api_docs_enabled=True).docs_enabled is True


def test_client_ip_ignores_forwarded_for_unless_proxies_are_trusted(monkeypatch: pytest.MonkeyPatch) -> None:
    from starlette.requests import Request

    from apps.api.deps import client_ip

    def request(headers: dict[str, str]) -> Request:
        scope = {"type": "http", "method": "GET", "path": "/", "query_string": b"", "client": ("10.0.0.9", 4321),
                 "headers": [(k.encode(), v.encode()) for k, v in headers.items()]}
        return Request(scope)

    spoofed = {"x-forwarded-for": "1.2.3.4"}
    assert client_ip(request(spoofed)) == "10.0.0.9"  # 默认不采信请求头，用对端地址
    assert client_ip(request({})) == "10.0.0.9"
    monkeypatch.setattr("apps.api.deps.get_settings", lambda: Settings(_env_file=None, trusted_proxy_hops=1))
    assert client_ip(request({"x-forwarded-for": "1.2.3.4, 10.0.0.1"})) == "10.0.0.1"  # 取倒数第 1 个：代理看到的对端
    assert client_ip(request({})) == "10.0.0.9"  # 没有请求头的直连请求仍用对端地址


def test_gateway_truncates_oversized_results() -> None:
    gateway = load_module("mcp_gateway_app", "services/mcp-gateway/app.py")
    big = ToolResult(content=[mt.TextContent(type="text", text="X" * 200_000)], is_error=False)
    assert gateway.measure(big) > 200_000
    cut = gateway.truncated_result(big, 4096)
    assert cut.is_error is True
    text = cut.content[0].text
    assert text.startswith("X" * 100) and "已截断" in text and len(text.encode("utf-8")) <= 4096
    small = ToolResult(content=[mt.TextContent(type="text", text="ok")], is_error=False)
    assert gateway.measure(small) < 100
