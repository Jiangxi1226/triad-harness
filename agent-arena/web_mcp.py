"""联网搜索 MCP 服务：由网关进程访问外部搜索与网页。

沙箱里的 Agent 仍然断网；搜索与抓取由本进程完成，结果经网关审计后返回。
provider 支持 duckduckgo（默认，无需密钥）、bing（cn.bing.com，无需密钥）、tavily、serper、searxng（自建实例）。
"""

from __future__ import annotations

import html as htmllib
import ipaddress
import os
import re
import socket
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import httpx
from fastmcp import FastMCP

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "packages" / "core"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from agentplatform.config import get_settings  # noqa: E402

mcp = FastMCP("web")

USER_AGENT = "Mozilla/5.0 (compatible; AgentPlatform/1.0)"
MAX_BODY = 2_000_000
MAX_FETCH_CHARS = 20_000
SEARXNG_TIMEOUT = 15
SEARXNG_COOLDOWN = 60.0
_searxng_down_until = 0.0


def _clean_query(query: str) -> str:
    """清洗搜索查询：去掉搜索引擎不认的 site:、OR/AND 与引号，保留关键词。"""
    text = re.sub(r"\bsite:\S+\s*", " ", query, flags=re.I)
    text = re.sub(r"\b(?:OR|AND)\b", " ", text)
    text = re.sub(r'["“”()]', " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text or query.strip()


def _strip_tags(value: str) -> str:
    return htmllib.unescape(re.sub(r"<[^>]+>", "", value)).strip()


def _clean_url(href: str) -> str:
    href = htmllib.unescape(href)
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    if parsed.netloc.endswith("duckduckgo.com") and parsed.path.startswith("/l/"):
        target = parse_qs(parsed.query).get("uddg")
        if target:
            return unquote(target[0])
    return href


def _search_duckduckgo(query: str, count: int) -> list[dict[str, str]]:
    response = httpx.post("https://html.duckduckgo.com/html/", data={"q": query},
                          headers={"User-Agent": USER_AGENT}, timeout=25, follow_redirects=True)
    response.raise_for_status()
    links = re.findall(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', response.text, re.S)
    snippets = re.findall(r'<a[^>]+class="result__snippet"[^>]*>(.*?)</a>', response.text, re.S)
    results = []
    for index, (href, title) in enumerate(links[:count]):
        results.append({"title": _strip_tags(title), "url": _clean_url(href),
                        "snippet": _strip_tags(snippets[index]) if index < len(snippets) else ""})
    return results


def _search_bing(query: str, count: int) -> list[dict[str, str]]:
    """Bing 网页搜索（cn.bing.com）：国内网络可达，无需密钥。"""
    response = httpx.get("https://cn.bing.com/search", params={"q": query, "setlang": "zh-CN"},
                         headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
                                  "Accept-Language": "zh-CN,zh;q=0.9"},
                         timeout=25, follow_redirects=True)
    response.raise_for_status()
    blocks = re.findall(r'<li class="b_algo".*?(?=<li class="b_algo"|</ol>)', response.text, re.S)
    results: list[dict[str, str]] = []
    for block in blocks:
        link = re.search(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not link:
            continue
        snippet = re.search(r'<p[^>]*>(.*?)</p>', block, re.S)
        results.append({"title": _strip_tags(link.group(2)), "url": _clean_url(link.group(1)),
                        "snippet": _strip_tags(snippet.group(1))[:600] if snippet else ""})
        if len(results) >= count:
            break
    return results


def _search_tavily(query: str, count: int, key: str) -> list[dict[str, str]]:
    if not key:
        raise ValueError("provider=tavily 需要配置 PLATFORM_WEB_SEARCH_API_KEY")
    response = httpx.post("https://api.tavily.com/search", json={
        "api_key": key, "query": query, "max_results": count, "search_depth": "basic",
    }, timeout=30)
    response.raise_for_status()
    return [{"title": str(item.get("title") or ""), "url": str(item.get("url") or ""),
             "snippet": str(item.get("content") or "")[:600]}
            for item in (response.json().get("results") or [])[:count]]


def _search_serper(query: str, count: int, key: str) -> list[dict[str, str]]:
    if not key:
        raise ValueError("provider=serper 需要配置 PLATFORM_WEB_SEARCH_API_KEY")
    response = httpx.post("https://google.serper.dev/search", json={"q": query, "num": count},
                          headers={"X-API-KEY": key}, timeout=30)
    response.raise_for_status()
    return [{"title": str(item.get("title") or ""), "url": str(item.get("link") or ""),
             "snippet": str(item.get("snippet") or "")[:600]}
            for item in (response.json().get("organic") or [])[:count]]


def _search_searxng(query: str, count: int, base_url: str, engines: str) -> list[dict[str, str]]:
    """自建 SearXNG：按查询语言选择 locale，只走配置的引擎，返回统一结构。"""
    global _searxng_down_until
    if time.monotonic() < _searxng_down_until:
        raise ValueError("SearXNG 刚刚失败过，暂时跳过")
    language = "zh-CN" if re.search(r"[\u4e00-\u9fff]", query) else "en"
    params: dict[str, str] = {"q": query, "format": "json", "language": language}
    if engines.strip():
        params["engines"] = engines.strip()
    try:
        response = httpx.get(f"{base_url.rstrip('/')}/search", params=params, timeout=SEARXNG_TIMEOUT)
        response.raise_for_status()
        payload = response.json()
    except Exception:
        _searxng_down_until = time.monotonic() + SEARXNG_COOLDOWN
        raise
    results: list[dict[str, str]] = []
    for item in (payload.get("results") or []):
        url = str(item.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            continue
        results.append({
            "title": str(item.get("title") or url).strip()[:300],
            "url": url,
            "snippet": str(item.get("content") or "").strip()[:600],
        })
        if len(results) >= count:
            break
    if not results:
        raise ValueError("SearXNG 未返回结果")
    return results


def _validate_url(url: str) -> str | None:
    try:
        parsed = urlparse(url)
    except ValueError:
        return "URL 格式非法"
    if parsed.scheme not in ("http", "https"):
        return "只支持 http/https 地址"
    if parsed.username or parsed.password:
        return "URL 不允许携带用户名或密码"
    host = (parsed.hostname or "").strip().rstrip(".")
    if not host:
        return "URL 缺少主机名"
    lowered = host.lower()
    if lowered == "localhost" or lowered.endswith((".localhost", ".local", ".internal", ".lan", ".home.arpa")):
        return "拒绝访问本地或内网域名"
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, ValueError) as exc:
        return f"域名解析失败：{exc}"
    if not infos:
        return "域名解析失败"
    for info in infos:
        raw_ip = str(info[4][0]).split("%", 1)[0]
        try:
            address = ipaddress.ip_address(raw_ip)
        except ValueError:
            return "域名解析到非法地址"
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
            address = address.ipv4_mapped
        if not address.is_global:
            return "拒绝访问内网或本机地址"
    return None


def _fetch(url: str) -> tuple[str, httpx.Response]:
    headers = {"User-Agent": USER_AGENT}
    with httpx.Client(timeout=25, headers=headers, follow_redirects=False) as client:
        current = url
        for _ in range(4):
            error = _validate_url(current)
            if error:
                raise ValueError(error)
            with client.stream("GET", current) as response:
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        return current, httpx.Response(response.status_code, headers=response.headers,
                                                       content=b"", request=response.request)
                    current = urljoin(current, location)
                    continue
                chunks: list[bytes] = []
                total = 0
                for chunk in response.iter_bytes():
                    remaining = MAX_BODY - total
                    if remaining <= 0:
                        break
                    if len(chunk) > remaining:
                        chunk = chunk[:remaining]
                    chunks.append(chunk)
                    total += len(chunk)
                rebuilt = httpx.Response(response.status_code, headers=response.headers,
                                         content=b"".join(chunks), request=response.request)
                return current, rebuilt
    raise ValueError("重定向次数过多")


def _html_to_text(value: str) -> str:
    value = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", value)
    value = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</h[1-6]>", "\n", value)
    value = re.sub(r"<[^>]+>", " ", value)
    value = htmllib.unescape(value)
    value = re.sub(r"[ \t\f\v]+", " ", value)
    value = re.sub(r"\n\s*\n+", "\n\n", value)
    return value.strip()


@mcp.tool
def web_search(query: str, max_results: int = 5) -> dict:
    """联网搜索，返回标题、链接与摘要；需要最新信息或外部资料时使用。"""
    text = str(query or "").strip()
    if not text:
        return {"ok": False, "error": "query 不能为空"}
    search_text = _clean_query(text)
    count = max(1, min(int(max_results or 5), 10))
    settings = get_settings()
    provider = str(settings.web_search_provider or "duckduckgo").strip().lower()
    fallback_error = ""
    try:
        if provider == "tavily":
            results = _search_tavily(search_text, count, settings.web_search_api_key)
        elif provider == "serper":
            results = _search_serper(search_text, count, settings.web_search_api_key)
        elif provider == "bing":
            results = _search_bing(search_text, count)
        elif provider == "searxng":
            try:
                results = _search_searxng(search_text, count, settings.searxng_url, settings.searxng_engines)
            except Exception as exc:  # noqa: BLE001 - 自建服务不可用时先退回 Bing，再退回 DuckDuckGo
                fallback_error = f"searxng: {type(exc).__name__}: {exc}"[:300]
                try:
                    results = _search_bing(search_text, count)
                    provider = "searxng->bing"
                except Exception:
                    results = _search_duckduckgo(search_text, count)
                    provider = "searxng->duckduckgo"
        else:
            provider = "duckduckgo"
            results = _search_duckduckgo(search_text, count)
    except Exception as exc:  # noqa: BLE001 - 搜索失败按错误结果返回，不抛给网关
        return {"ok": False, "provider": provider, "error": f"{type(exc).__name__}: {exc}"[:500]}
    payload: dict = {"ok": True, "provider": provider, "query": text, "results": results}
    if search_text != text:
        payload["search_query"] = search_text
    if fallback_error:
        payload["fallback_error"] = fallback_error
    return payload


@mcp.tool
def web_fetch(url: str, max_chars: int = 8000) -> dict:
    """抓取网页正文并转成纯文本；只支持 http/https，内网与本机地址会被拒绝。"""
    target = str(url or "").strip()
    if not target:
        return {"ok": False, "error": "url 不能为空"}
    limit = max(500, min(int(max_chars or 8000), MAX_FETCH_CHARS))
    try:
        final, response = _fetch(target)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:500]}
    content_type = response.headers.get("content-type", "")
    if content_type and not any(token in content_type.lower() for token in ("html", "text")):
        return {"ok": False, "url": final, "status": response.status_code,
                "error": f"不支持的内容类型：{content_type}"}
    try:
        raw_text = response.text
    except Exception:  # noqa: BLE001 - 异常编码按 UTF-8 容错读取
        raw_text = response.content.decode("utf-8", errors="replace")
    text = _html_to_text(raw_text[:MAX_BODY])
    return {"ok": True, "url": final, "status": response.status_code,
            "content": text[:limit], "truncated": len(text) > limit}


if __name__ == "__main__":
    mcp.run(transport="http", host="127.0.0.1",
            port=int(os.environ.get("WEB_MCP_PORT", "8811")), show_banner=False)
