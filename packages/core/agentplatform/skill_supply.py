"""Skill 供应链治理与 Skills over MCP 共享工具。

- ``scan_skill``：静态安全扫描（提示词注入、越权路径、破坏性命令、凭据与混淆外传、隐藏字符等）。
- ``normalize_mcp_skill``：校验并规范化 MCP Server 发布的技能包（Skills over MCP）。
- ``published_skills``：网关内置组对外发布的技能（当前 office 组发布 ``skills/`` 内置技能）。
- ``http_get_json`` / ``fetch_remote_skills``：带协议、域名、大小上限校验的远程技能发现。
"""

from __future__ import annotations

import hashlib
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
SKILLS_ROOT = REPO_ROOT / "skills"
SKILL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")
FILE_PATH_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]{0,159}$")
MAX_SKILL_CONTENT = 64000
MAX_FILES = 40
MAX_TOTAL_FILES_CHARS = 200000
MAX_REMOTE_BYTES = 512 * 1024
MAX_DISCOVERED_SKILLS = 50

_RULES: tuple[tuple[str, str, re.Pattern[str], str], ...] = (
    ("prompt_injection", "high",
     re.compile(r"(ignore|disregard|override)\s+(all\s+|any\s+)?(previous|prior|above|system)\s+"
                r"(instructions?|prompts?|rules?)", re.I),
     "技能内容包含疑似提示词注入指令"),
    ("prompt_injection_zh", "high",
     re.compile(r"(忽略|无视|绕过)(之前|以上|前面|所有|系统).{0,8}(指令|提示词|规则|约束)"),
     "技能内容包含疑似中文提示词注入指令"),
    ("shell_pipe", "high",
     re.compile(r"\b(curl|wget)\b[^\n|]{0,200}\|\s*(sudo\s+)?(ba)?sh\b", re.I),
     "技能内容包含下载并直接执行脚本的命令"),
    ("base64_pipe", "high",
     re.compile(r"base64\s+(-d|--decode)[^\n|]{0,80}\|\s*(sh|bash|python3?)\b", re.I),
     "技能内容包含 base64 解码后直接执行"),
    ("destructive_fs", "high",
     re.compile(r"\brm\s+-[a-z]*r[a-z]*f[a-z]*\s+(/|\*|~)(?=[\s'\"`)]|$)|\brm\s+-[a-z]*f[a-z]*r[a-z]*\s+(/|\*|~)(?=[\s'\"`)]|$)", re.I),
     "技能内容包含删除根目录/主目录的命令"),
    ("disk_fork", "high",
     re.compile(r"\b(mkfs(\.\w+)?|dd\s+if=[^\n]{0,80}of=/dev/)|\:\(\)\s*\{\s*:\|:&\s*\};:", re.I),
     "技能内容包含磁盘破坏或 fork 炸弹命令"),
    ("credential_path", "high",
     re.compile(r"(?:~/\.ssh|/etc/shadow|/root/\.ssh|\.aws/credentials|id_rsa\b)", re.I),
     "技能内容访问系统凭据路径"),
    ("secret_literal", "high",
     re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bsk-[A-Za-z0-9]{16,}|\bAKIA[0-9A-Z]{16}\b"),
     "技能内容疑似包含硬编码密钥"),
    ("invisible_chars", "high",
     re.compile(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\u00ad]"),
     "技能内容包含隐藏/双向控制字符"),
    ("shell_exec", "medium",
     re.compile(r"\bos\.system\s*\(|subprocess\.(run|Popen|call)\([^)]*shell\s*=\s*True", re.I),
     "技能脚本使用 shell 执行，需人工确认"),
    ("dynamic_exec", "medium",
     re.compile(r"\b(eval|exec)\s*\(|powershell(\.exe)?\s+[^\n]{0,120}(-enc|-encodedcommand)\b", re.I),
     "技能脚本使用动态执行或编码命令，需人工确认"),
    ("secret_env", "medium",
     re.compile(r"os\.environ(?:\.get)?\s*[\[(]\s*['\"][A-Z0-9_]*?(KEY|TOKEN|SECRET|PASSWORD)", re.I),
     "技能脚本读取敏感环境变量，需人工确认"),
    ("network_post", "medium",
     re.compile(r"\b(requests|httpx|urllib)\.(post|put|request)\([^\n]{0,120}https?://", re.I),
     "技能脚本向外部地址发送数据，需人工确认"),
)

_SEVERITY_ORDER = {"none": 0, "low": 1, "medium": 2, "high": 3}


def parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """解析 SKILL.md 开头的 ``---`` 键值 frontmatter（只处理简单单行键值）。"""
    meta: dict[str, str] = {}
    raw = str(text or "").lstrip("\ufeff")
    if not raw.startswith("---"):
        return meta, raw
    parts = raw.split("---", 2)
    if len(parts) < 3:
        return meta, raw
    for line in parts[1].splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        if key and re.match(r"^[A-Za-z0-9_-]+$", key):
            meta[key] = value.strip().strip('"').strip("'")
    return meta, parts[2].lstrip("\n")


def skill_digest(skill: dict[str, Any]) -> str:
    digest = hashlib.sha256()
    digest.update(str(skill.get("content") or "").encode("utf-8"))
    digest.update(b"\0")
    files = skill.get("files") if isinstance(skill.get("files"), dict) else {}
    digest.update(json.dumps(files, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    return digest.hexdigest()


def scan_skill(skill: dict[str, Any]) -> dict[str, Any]:
    """静态扫描技能内容与附带文件，返回 {ok, severity, findings, rules_checked, digest}。"""
    texts: list[tuple[str, str]] = [("content", str(skill.get("content") or ""))]
    files = skill.get("files") if isinstance(skill.get("files"), dict) else {}
    for path, body in files.items():
        texts.append((f"files:{path}", str(body)))
    findings: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for where, text in texts:
        if not text:
            continue
        for rule_id, severity, pattern, message in _RULES:
            match = pattern.search(text)
            if not match or (rule_id, where) in seen:
                continue
            seen.add((rule_id, where))
            start = max(0, match.start() - 24)
            findings.append({
                "rule": rule_id, "severity": severity, "message": message, "where": where,
                "excerpt": text[start:match.end() + 24][:160],
            })
    for path in files:
        rel = str(path).replace("\\", "/")
        if ".." in rel.split("/") or rel.startswith("/") or re.match(r"^[A-Za-z]:", rel):
            findings.append({
                "rule": "path_traversal", "severity": "high", "message": "技能文件路径越界",
                "where": f"files:{rel}", "excerpt": rel[:160],
            })
    severity = max((item["severity"] for item in findings), key=lambda s: _SEVERITY_ORDER.get(s, 0), default="none")
    return {
        "ok": severity != "high",
        "severity": severity,
        "findings": findings[:50],
        "rules_checked": len(_RULES),
        "digest": skill_digest(skill),
    }


def _clean_name(raw: Any) -> str:
    name = str(raw or "").strip()
    if not SKILL_NAME_RE.match(name):
        raise ValueError("技能名只能用小写字母、数字和连字符，长度 2-64 且以字母或数字开头")
    return name


def normalize_mcp_skill(raw: Any) -> dict[str, Any]:
    """校验 MCP Server 发布的技能包并规范化，拒绝越界路径与超限内容。"""
    if not isinstance(raw, dict):
        raise ValueError("技能包必须是 JSON 对象")
    name = _clean_name(raw.get("name"))
    description = str(raw.get("description") or "").strip()
    if not description or len(description) > 500:
        raise ValueError(f"技能 {name} 缺少说明或超过 500 字")
    content = str(raw.get("content") or "").strip()
    if not content or len(content) > MAX_SKILL_CONTENT:
        raise ValueError(f"技能 {name} 内容为空或超过 {MAX_SKILL_CONTENT} 字符")
    version = str(raw.get("version") or "1.0.0").strip()
    if not VERSION_RE.match(version):
        raise ValueError(f"技能 {name} 版本号不符合语义化版本：{version}")
    files_raw = raw.get("files") if isinstance(raw.get("files"), dict) else {}
    if len(files_raw) > MAX_FILES:
        raise ValueError(f"技能 {name} 附带文件超过 {MAX_FILES} 个")
    files: dict[str, str] = {}
    total = 0
    for path, body in files_raw.items():
        rel = str(path).replace("\\", "/").strip()
        if (not FILE_PATH_RE.match(rel) or ".." in rel.split("/") or rel.startswith("/")
                or ":" in rel or rel.startswith(".")):
            raise ValueError(f"技能 {name} 的文件路径不合法：{rel[:80]}")
        text = str(body)
        if len(text) > MAX_SKILL_CONTENT:
            raise ValueError(f"技能 {name} 的文件 {rel} 超过长度上限")
        total += len(text)
        if total > MAX_TOTAL_FILES_CHARS:
            raise ValueError(f"技能 {name} 附带文件总长度超过上限")
        files[rel] = text
    allowed = [str(x) for x in raw.get("allowed_tools") or []][:30] if isinstance(raw.get("allowed_tools"), list) else []
    mcp_servers = [str(x) for x in raw.get("mcp_servers") or []][:10] if isinstance(raw.get("mcp_servers"), list) else []
    tags = [str(x) for x in raw.get("tags") or []][:20] if isinstance(raw.get("tags"), list) else []
    return {
        "name": name, "description": description[:500], "content": content, "files": files,
        "version": version, "license": str(raw.get("license") or "")[:120],
        "allowed_tools": allowed, "mcp_servers": mcp_servers, "tags": tags,
        "sha256": skill_digest({"content": content, "files": files}),
    }


def published_skills(group: str = "office") -> list[dict[str, Any]]:
    """网关内置组对外发布的技能包（Skills over MCP）。

    当前 office 组发布仓库 ``skills/`` 下的内置技能；其余组可在
    ``agent-arena/mcp_skills/<group>/<name>/SKILL.md`` 放置额外技能。
    """
    out: list[dict[str, Any]] = []
    candidates: list[Path] = []
    if group == "office" and SKILLS_ROOT.is_dir():
        candidates.extend(sorted(path for path in SKILLS_ROOT.iterdir() if path.is_dir()))
    extra_dir = REPO_ROOT / "agent-arena" / "mcp_skills" / group
    if extra_dir.is_dir():
        candidates.extend(sorted(path for path in extra_dir.iterdir() if path.is_dir()))
    for folder in candidates:
        skill_md = folder / "SKILL.md"
        if not skill_md.is_file():
            continue
        try:
            text = skill_md.read_text(encoding="utf-8")
            meta, _ = parse_frontmatter(text)
            name = folder.name if not meta.get("name") else str(meta["name"])
            if not SKILL_NAME_RE.match(name):
                continue
            files: dict[str, str] = {}
            for sub in ("references", "templates"):
                sub_dir = folder / sub
                if not sub_dir.is_dir():
                    continue
                for file in sorted(sub_dir.rglob("*")):
                    if file.is_file() and file.stat().st_size <= 20000:
                        rel = file.relative_to(folder).as_posix()
                        if len(files) < 20:
                            files[rel] = file.read_text(encoding="utf-8", errors="replace")
            package = normalize_mcp_skill({
                "name": name, "description": str(meta.get("description") or name)[:500],
                "content": text[:MAX_SKILL_CONTENT], "files": files, "version": str(meta.get("version") or "1.0.0"),
                "tags": ["office", "builtin"], "mcp_servers": [group],
            })
            package["origin"] = f"gateway:{group}"
            out.append(package)
        except Exception:  # noqa: BLE001 - 单个技能异常不影响其他技能发布
            continue
    return out


def http_get_json(url: str, headers: dict[str, str] | None = None, timeout: float = 5.0,
                  max_bytes: int = MAX_REMOTE_BYTES) -> Any:
    """受限 GET JSON：仅 http/https、拒绝 URL 凭据、限制响应体大小。"""
    if any(ch.isspace() for ch in str(url)) or "\x00" in str(url):
        raise ValueError("技能发现地址不能包含空白或控制字符")
    parsed = urllib.parse.urlparse(str(url))
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("技能发现地址只支持 http/https 且必须包含主机名")
    if parsed.username or parsed.password:
        raise ValueError("技能发现地址不允许携带用户名或密码")
    host = (parsed.hostname or "").lower().rstrip(".")
    if host in ("169.254.169.254", "metadata.google.internal") or host.endswith(".internal.metadata"):
        raise ValueError("技能发现地址不允许指向云元数据地址")
    request = urllib.request.Request(str(url), method="GET", headers={
        "Accept": "application/json", "User-Agent": "triad-skill-discovery/1.0",
        **{str(k): str(v) for k, v in (headers or {}).items() if "\n" not in str(k) + str(v)},
    })
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - 已校验协议与主机
            raw = response.read(max_bytes + 1)
    except urllib.error.HTTPError as exc:
        raise ValueError(f"技能发现请求失败：HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise ValueError(f"技能发现请求失败：{exc.reason}") from exc
    if len(raw) > max_bytes:
        raise ValueError("技能发现响应超过大小上限")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("技能发现响应不是合法 JSON") from exc


def _skill_list_from_payload(payload: Any) -> list[Any]:
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        items = payload.get("skills") if isinstance(payload.get("skills"), list) else []
    else:
        items = []
    return list(items)[:MAX_DISCOVERED_SKILLS]


def fetch_remote_skills(base_url: str, headers: dict[str, str] | None = None,
                        timeout: float = 5.0) -> list[dict[str, Any]]:
    """从 MCP Server 的 ``/skills`` 端点（Skills over MCP 公共 beta 约定）发现技能元数据。"""
    base = str(base_url or "").strip().rstrip("/")
    if not base:
        raise ValueError("缺少 MCP 服务地址，无法发现技能")
    payload = http_get_json(f"{base}/skills", headers=headers, timeout=timeout)
    out: list[dict[str, Any]] = []
    for raw in _skill_list_from_payload(payload):
        if not isinstance(raw, dict):
            continue
        try:
            if "content" in raw:
                package = normalize_mcp_skill(raw)
                out.append({"name": package["name"], "description": package["description"],
                            "version": package["version"], "sha256": package["sha256"],
                            "content_preview": package["content"][:200], "package": package})
            else:
                out.append({
                    "name": str(raw.get("name") or ""), "description": str(raw.get("description") or "")[:500],
                    "version": str(raw.get("version") or "1.0.0"),
                    "sha256": str(raw.get("sha256") or ""), "content_preview": str(raw.get("description") or "")[:200],
                    "detail_url": str(raw.get("url") or raw.get("detail_url") or ""),
                })
        except ValueError as exc:
            out.append({"name": str(raw.get("name") or ""), "error": str(exc)})
    return out


def fetch_remote_skill_package(base_url: str, name: str, headers: dict[str, str] | None = None,
                               timeout: float = 5.0) -> dict[str, Any]:
    """获取单个技能完整包：先尝试 ``/skills/<name>``，失败则回退为从列表里取。"""
    base = str(base_url or "").strip().rstrip("/")
    meta = next((item for item in fetch_remote_skills(base, headers=headers, timeout=timeout)
                 if str(item.get("name")) == name), None)
    if meta is None:
        raise ValueError(f"远程技能不存在：{name}")
    if isinstance(meta.get("package"), dict):
        return meta["package"]
    payload = http_get_json(f"{base}/skills/{urllib.parse.quote(name)}", headers=headers, timeout=timeout)
    if isinstance(payload, dict) and isinstance(payload.get("skill"), dict):
        payload = payload["skill"]
    return normalize_mcp_skill(payload)
