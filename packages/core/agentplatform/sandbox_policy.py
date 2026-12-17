"""Sandbox SPI：把租户配置解析成 Worker 可执行的沙箱策略（模式/网络/超时/输出上限）。

被 blueprint.runtime_spi 与 worker 执行期共同引用，避免「配置只落库、运行时不生效」。
"""

from __future__ import annotations

from typing import Any

SANDBOX_MODES = ("read-only", "workspace-write", "danger-full-access")


def resolve_sandbox_policy(config: dict[str, Any] | None) -> dict[str, Any]:
    """把 SPI/治理页的 sandbox 配置归一成运行时策略。"""
    cfg = config or {}
    mode_explicit = bool(cfg.get("mode") or cfg.get("kind") in SANDBOX_MODES)
    mode = str(cfg.get("mode") or cfg.get("kind") or "workspace-write")
    if mode not in SANDBOX_MODES:
        mode = "workspace-write"
    network_explicit = bool(cfg.get("network") or cfg.get("network_access") is not None)
    network = str(cfg.get("network") or ("allow" if cfg.get("network_access") else "none"))
    if network not in ("none", "allowlist", "allow"):
        network = "none"
    allowlist = cfg.get("network_allowlist") if isinstance(cfg.get("network_allowlist"), list) else []
    try:
        timeout_s = max(1, min(int(cfg.get("timeout_s", 30)), 600))
    except (TypeError, ValueError):
        timeout_s = 30
    try:
        max_output_kb = max(4, min(int(cfg.get("max_output_kb", 64)), 4096))
    except (TypeError, ValueError):
        max_output_kb = 64
    return {
        "mode": mode,
        "mode_explicit": mode_explicit,
        "network": network,
        "network_explicit": network_explicit,
        "network_allowlist": [str(host).strip() for host in allowlist if str(host).strip()][:50],
        "timeout_s": timeout_s,
        "max_output_kb": max_output_kb,
    }


def network_host_allowed(policy: dict[str, Any], host: str) -> bool:
    """网络策略判定：allow 放行全部，none 拒绝全部，allowlist 仅放行白名单域名及子域。"""
    network = str(policy.get("network") or "none")
    clean = (host or "").strip().lower().split(":")[0]
    if not clean:
        return network == "allow"
    if network == "allow":
        return True
    if network == "none":
        return False
    allowlist = [str(item).lower().lstrip(".") for item in (policy.get("network_allowlist") or [])]
    return any(clean == item or clean.endswith("." + item) for item in allowlist)
