"""视觉识别与校验：把页面、图片、PDF 与办公文档渲染成图片，再交给视觉模型审阅。

用于两类任务：
1. Agent 生成了 HTML 页面或办公文档，需要确认「看起来对不对、有没有空白/错位/截断」；
2. 用户给了截图或设计稿，需要按检查清单逐项核对。

网关与 Worker 共用这一层；渲染依赖本机浏览器（Edge）、PyMuPDF 与 Office（可选）。
"""

from __future__ import annotations

import base64
import json
import logging
import mimetypes
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select

from .db import db_session
from .model_profiles import resolve as resolve_model
from .models import ModelProfile

logger = logging.getLogger(__name__)

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
OFFICE_SUFFIXES = {".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt"}
HTML_SUFFIXES = {".html", ".htm"}
MAX_RENDER_PAGES = 4
MAX_VISION_PAGES = 3
DEFAULT_PROMPT = (
    "你是严格的视觉验收员。检查这张图片里：页面/文档是否完整渲染、文字是否清晰可读、"
    "是否有空白区域、元素重叠、内容截断或明显的排版错误；如果要求里给出了检查项，逐项核对。"
    "只输出一个 JSON 对象，不要额外文字："
    '{"ok": true/false, "score": 0-100, "summary": "一句话结论", "issues": ["具体问题"]}'
)


class VisionError(RuntimeError):
    pass


def _edge_exe() -> str | None:
    candidates = [
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return shutil.which("msedge") or shutil.which("chrome") or shutil.which("chromium")


def _screenshot(target: str, out: Path) -> bool:
    edge = _edge_exe()
    if not edge:
        return False
    out.parent.mkdir(parents=True, exist_ok=True)
    url = target
    if "://" not in target:
        url = Path(target).resolve().as_uri()
    command = [
        edge, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
        "--disable-extensions", "--window-size=1440,1100", "--virtual-time-budget=8000",
        f"--screenshot={out}", url,
    ]
    try:
        proc = subprocess.run(command, capture_output=True, text=True, timeout=90)
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("页面截图失败：%s", exc)
        return False
    return proc.returncode == 0 and out.is_file() and out.stat().st_size > 1024


def _pdf_pages(pdf: Path, out_dir: Path, limit: int = MAX_RENDER_PAGES) -> list[Path]:
    try:
        import fitz  # PyMuPDF
    except ImportError:
        return []
    pages: list[Path] = []
    try:
        doc = fitz.open(str(pdf))
        for index in range(min(len(doc), limit)):
            pix = doc.load_page(index).get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
            out = out_dir / f"page-{index + 1}.png"
            pix.save(str(out))
            pages.append(out)
        doc.close()
    except Exception as exc:  # noqa: BLE001
        logger.warning("PDF 渲染失败：%s", exc)
    return pages


def _office_to_pdf(path: Path, out_dir: Path) -> Path | None:
    """用本机 Office 把 Word/Excel/PowerPoint 导出成 PDF；没有 Office 时返回 None。"""
    target = out_dir / f"{path.stem}.pdf"
    try:
        import pythoncom  # type: ignore
        import win32com.client  # type: ignore
    except ImportError:
        return None
    suffix = path.suffix.lower()
    app = None
    try:
        pythoncom.CoInitialize()
        if suffix in (".docx", ".doc"):
            app = win32com.client.DispatchEx("Word.Application")
            app.Visible = False
            doc = app.Documents.Open(str(path.resolve()), ReadOnly=True)
            doc.ExportAsFixedFormat(str(target), 17)  # wdExportFormatPDF
            doc.Close(False)
        elif suffix in (".xlsx", ".xls"):
            app = win32com.client.DispatchEx("Excel.Application")
            app.Visible = False
            app.DisplayAlerts = False
            book = app.Workbooks.Open(str(path.resolve()), ReadOnly=True)
            book.ExportAsFixedFormat(0, str(target))  # xlTypePDF
            book.Close(False)
        elif suffix in (".pptx", ".ppt"):
            app = win32com.client.DispatchEx("PowerPoint.Application")
            presentation = app.Presentations.Open(str(path.resolve()), WithWindow=False)
            presentation.SaveAs(str(target), 32)  # ppSaveAsPDF
            presentation.Close()
        if target.is_file():
            return target
    except Exception as exc:  # noqa: BLE001 - 没装 Office / COM 被禁用时降级
        logger.warning("Office 转 PDF 失败：%s", exc)
    finally:
        if app is not None:
            try:
                app.Quit()
            except Exception:  # noqa: BLE001
                pass
            try:
                pythoncom.CoUninitialize()
            except Exception:  # noqa: BLE001
                pass
    return None


def render_target(target: str, *, out_dir: Path, max_pages: int = MAX_RENDER_PAGES,
                  workspace: Path | None = None) -> dict[str, Any]:
    """把页面或文件渲染成 PNG 列表；返回 {ok, pages, source, note}。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    raw = str(target or "").strip()
    if not raw:
        raise VisionError("target 不能为空")
    if raw.startswith(("http://", "https://")):
        shot = out_dir / "page-1.png"
        ok = _screenshot(raw, shot)
        return {"ok": ok, "pages": [shot] if ok else [], "source": raw, "kind": "url",
                "note": None if ok else "页面截图失败：请确认地址可访问且本机 Edge 可用"}
    path = Path(raw).expanduser()
    if not path.is_absolute():
        base = workspace or Path.cwd()
        path = (base / raw).resolve()
    if not path.is_file():
        raise VisionError(f"文件不存在：{path}")
    suffix = path.suffix.lower()
    if suffix in IMAGE_SUFFIXES:
        return {"ok": True, "pages": [path], "source": str(path), "kind": "image", "note": None}
    if suffix == ".pdf":
        pages = _pdf_pages(path, out_dir, max_pages)
        return {"ok": bool(pages), "pages": pages, "source": str(path), "kind": "pdf",
                "note": None if pages else "PDF 渲染失败"}
    if suffix in HTML_SUFFIXES:
        shot = out_dir / "page-1.png"
        ok = _screenshot(str(path), shot)
        return {"ok": ok, "pages": [shot] if ok else [], "source": str(path), "kind": "html",
                "note": None if ok else "HTML 截图失败：请确认本机 Edge 可用"}
    if suffix in OFFICE_SUFFIXES:
        pdf = _office_to_pdf(path, out_dir)
        if pdf is None:
            return {"ok": False, "pages": [], "source": str(path), "kind": "office",
                    "note": "办公文档转图片失败：本机未安装可用的 Office 或 COM 自动化被禁用"}
        pages = _pdf_pages(pdf, out_dir, max_pages)
        return {"ok": bool(pages), "pages": pages, "source": str(path), "kind": "office", "note": None}
    return {"ok": False, "pages": [], "source": str(path), "kind": "unsupported",
            "note": f"不支持的预览类型：{suffix or '无扩展名'}"}


def _vision_profile(model_profile_id: str | None = None) -> Any:
    with db_session(admin=True) as db:
        if model_profile_id:
            row = db.execute(select(ModelProfile).where(ModelProfile.id == uuid.UUID(model_profile_id))).scalar_one_or_none()
            if row is None or not row.enabled:
                raise VisionError("指定的视觉模型不存在或已停用")
            return resolve_model(row)
        rows = list(db.execute(select(ModelProfile).where(ModelProfile.enabled.is_(True))).scalars().all())
    candidates = [row for row in rows if "vl" in str(row.model).lower() or "vision" in str(row.model).lower()
                  or "omni" in str(row.model).lower() or "ocr" in str(row.model).lower()]
    if not candidates:
        raise VisionError("没有可用的视觉模型：请在模型管理里启用一个 VL/Vision 模型")
    # 通用视觉模型优先，纯 OCR 模型放最后
    candidates.sort(key=lambda row: ("ocr" in str(row.model).lower(), "plus" not in str(row.model).lower()))
    return resolve_model(candidates[0])


def _data_url(path: Path) -> str:
    mime = mimetypes.guess_type(str(path))[0] or "image/png"
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def _parse_review(text: str) -> dict[str, Any]:
    raw = text.strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw.startswith("json"):
            raw = raw[4:]
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return {
                "ok": bool(data.get("ok")),
                "score": max(0, min(100, int(data.get("score") or 0))),
                "summary": str(data.get("summary") or "")[:1000],
                "issues": [str(item)[:500] for item in (data.get("issues") or [])][:20],
            }
    except (TypeError, ValueError):
        pass
    lowered = raw.lower()
    ok = not any(word in lowered for word in ("不通过", "错误", "缺失", "重叠", "空白页", "failed", "error"))
    return {"ok": ok, "score": 70 if ok else 30, "summary": raw[:1000] or "视觉模型没有返回内容",
            "issues": [] if ok else [raw[:500]]}


def _review_page(profile: Any, image: Path, prompt: str) -> dict[str, Any]:
    payload = {
        "model": profile.model,
        "temperature": 0,
        "max_tokens": 1200,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": _data_url(image)}},
            ],
        }],
    }
    headers = {"Authorization": f"Bearer {profile.api_key}", "Content-Type": "application/json"}
    started = time.monotonic()
    try:
        response = httpx.post(f"{profile.base_url.rstrip('/')}/chat/completions", json=payload,
                              headers=headers, timeout=120)
        response.raise_for_status()
        data = response.json()
        text = str((data.get("choices") or [{}])[0].get("message", {}).get("content") or "")
        review = _parse_review(text)
        review["model"] = profile.model
        review["latency_ms"] = int((time.monotonic() - started) * 1000)
        return review
    except httpx.HTTPError as exc:
        detail = ""
        if isinstance(exc, httpx.HTTPStatusError):
            detail = exc.response.text[:500]
        raise VisionError(f"视觉模型调用失败：{exc} {detail}".strip()) from exc


def visual_review(target: str, *, prompt: str = "", model_profile_id: str | None = None,
                  out_dir: Path | None = None, max_pages: int = MAX_VISION_PAGES,
                  workspace: Path | None = None) -> dict[str, Any]:
    """渲染目标并逐页交给视觉模型审阅，返回结构化结论。"""
    out = out_dir or (Path(tempfile.gettempdir()) / "agent-visual" / str(int(time.time() * 1000)))
    rendered = render_target(target, out_dir=out, max_pages=max_pages, workspace=workspace)
    if not rendered["ok"] or not rendered["pages"]:
        return {"ok": False, "summary": rendered.get("note") or "目标无法渲染", "issues": [],
                "source": rendered.get("source"), "kind": rendered.get("kind"), "pages": []}
    profile = _vision_profile(model_profile_id)
    instruction = DEFAULT_PROMPT + (f"\n\n本轮额外检查项：{prompt.strip()}" if prompt.strip() else "")
    reviews = [_review_page(profile, page, instruction) for page in rendered["pages"][:max_pages]]
    issues = [item for review in reviews for item in review.get("issues") or []]
    ok = all(review.get("ok") for review in reviews)
    scores = [int(review.get("score") or 0) for review in reviews]
    return {
        "ok": ok,
        "score": min(scores) if scores else 0,
        "summary": "；".join(filter(None, [str(review.get("summary") or "") for review in reviews]))[:2000],
        "issues": issues[:30],
        "model": profile.model,
        "prompt": instruction,
        "source": rendered.get("source"),
        "kind": rendered.get("kind"),
        "pages": [{"path": str(page), "review": review}
                  for page, review in zip(rendered["pages"], reviews)],
    }
