"""办公产物视觉校验：PDF/PPTX 渲染、空白页检测、可选 OCR 与语音转写。

  python tools/media.py render-pdf report.pdf --out .runtime/render --dpi 110
  python tools/media.py render-pptx deck.pptx --out .runtime/render
  python tools/media.py validate deck.pptx
  python tools/media.py ocr scan.png --lang chi_sim+eng
  python tools/media.py transcribe meeting.mp3 --model small

PDF 渲染依赖 PyMuPDF；PPTX 在 Windows 上优先用 PowerPoint COM，Linux 上回退 LibreOffice。
OCR/ASR 是可选能力：依赖未安装时返回 available=false，不影响本地/ Linux 主流程。
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

BLANK_RATIO = 0.001


def _parse_pages(spec: str, count: int) -> list[int]:
    if not spec.strip():
        return list(range(1, count + 1))
    pages: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start, end = part.split("-", 1)
            pages.update(range(max(1, int(start)), min(count, int(end)) + 1))
        else:
            page = int(part)
            if 1 <= page <= count:
                pages.add(page)
    return sorted(pages)


def _ink_ratio(path: Path) -> float | None:
    try:
        from PIL import Image
    except ImportError:
        return None
    with Image.open(path) as image:
        rgb = image.convert("RGB")
        width, height = rgb.size
        if not width or not height:
            return 0.0
        pixels = rgb.load()
        step = max(1, min(width, height) // 120)
        sampled = 0
        ink = 0
        for y in range(0, height, step):
            for x in range(0, width, step):
                r, g, b = pixels[x, y]
                sampled += 1
                if r < 245 or g < 245 or b < 245:
                    ink += 1
        return round(ink / sampled, 6) if sampled else 0.0


def render_pdf(path: Path, out_dir: Path, dpi: int = 110, pages: str = "") -> dict[str, Any]:
    import pymupdf

    out_dir.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(str(path))
    try:
        selected = _parse_pages(pages, doc.page_count)
        result = []
        for number in selected:
            page = doc[number - 1]
            pix = page.get_pixmap(dpi=dpi, alpha=False)
            target = out_dir / f"page-{number:04d}.png"
            pix.save(str(target))
            ratio = _ink_ratio(target)
            result.append({"page": number, "path": str(target), "width": pix.width, "height": pix.height,
                           "ink_ratio": ratio, "blank": ratio is not None and ratio < BLANK_RATIO})
        return {"file": str(path), "page_count": doc.page_count, "rendered": result,
                "blank_pages": [item["page"] for item in result if item["blank"]]}
    finally:
        doc.close()


def _render_pptx_com(path: Path, out_dir: Path) -> dict[str, Any]:
    import win32com.client  # type: ignore[import-not-found]

    app = win32com.client.Dispatch("PowerPoint.Application")
    presentation = None
    try:
        presentation = app.Presentations.Open(str(path), ReadOnly=True, Untitled=False, WithWindow=False)
        result = []
        for index in range(1, presentation.Slides.Count + 1):
            target = out_dir / f"slide-{index:04d}.png"
            presentation.Slides(index).Export(str(target), "PNG", 1600, 900)
            ratio = _ink_ratio(target)
            result.append({"slide": index, "path": str(target), "ink_ratio": ratio,
                           "blank": ratio is not None and ratio < BLANK_RATIO})
        return {"file": str(path), "slide_count": presentation.Slides.Count, "method": "powerpoint-com",
                "rendered": result, "blank_slides": [item["slide"] for item in result if item["blank"]]}
    finally:
        if presentation is not None:
            try:
                presentation.Close()
            except Exception:  # noqa: BLE001
                pass
        try:
            app.Quit()
        except Exception:  # noqa: BLE001
            pass


def _render_pptx_libreoffice(path: Path, out_dir: Path) -> dict[str, Any]:
    office = shutil.which("soffice") or shutil.which("libreoffice")
    if not office:
        raise RuntimeError("没有 PowerPoint COM，也没有 LibreOffice；无法渲染 PPTX")
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([office, "--headless", "--convert-to", "pdf", "--outdir", tmp, str(path)],
                       check=True, capture_output=True, timeout=180)
        pdf = Path(tmp) / (path.stem + ".pdf")
        if not pdf.is_file():
            raise RuntimeError("LibreOffice 没有生成 PDF")
        result = render_pdf(pdf, out_dir)
        result["method"] = "libreoffice"
        result["file"] = str(path)
        return result


def render_pptx(path: Path, out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        return _render_pptx_com(path, out_dir)
    except Exception as com_error:  # noqa: BLE001 - Windows 上没有 pywin32 / PowerPoint 时回退
        try:
            return _render_pptx_libreoffice(path, out_dir)
        except Exception as lo_error:  # noqa: BLE001
            raise RuntimeError(f"PPTX 渲染失败：COM={com_error}; LibreOffice={lo_error}") from lo_error


def validate(path: Path) -> dict[str, Any]:
    suffix = path.suffix.lower()
    with tempfile.TemporaryDirectory() as tmp:
        out_dir = Path(tmp)
        if suffix == ".pdf":
            result = render_pdf(path, out_dir, dpi=72)
            return {"file": str(path), "kind": "pdf", "ok": not result["blank_pages"], **result}
        if suffix == ".pptx":
            result = render_pptx(path, out_dir)
            return {"file": str(path), "kind": "pptx", "ok": not result["blank_slides"], **result}
        raise RuntimeError("validate 支持 .pdf 与 .pptx；.docx 请先用 pdf-report 技能转 PDF")


def ocr(path: Path, lang: str) -> dict[str, Any]:
    if not shutil.which("tesseract"):
        return {"available": False, "reason": "未安装 tesseract 可执行文件"}
    try:
        import pytesseract  # type: ignore[import-not-found]
        from PIL import Image
    except ImportError as exc:
        return {"available": False, "reason": f"未安装 pytesseract/Pillow：{exc}"}
    text = pytesseract.image_to_string(Image.open(path), lang=lang)
    return {"available": True, "file": str(path), "lang": lang, "text": text}


def transcribe(path: Path, model: str, language: str) -> dict[str, Any]:
    try:
        from faster_whisper import WhisperModel  # type: ignore[import-not-found]
    except ImportError:
        try:
            import whisper  # type: ignore[import-not-found]
        except ImportError:
            return {"available": False, "reason": "未安装 faster-whisper 或 openai-whisper"}
        result = whisper.load_model(model).transcribe(str(path), language=language)
        return {"available": True, "file": str(path), "model": model,
                "text": result.get("text", ""), "segments": result.get("segments", [])}
    segments, info = WhisperModel(model, device="auto", compute_type="auto").transcribe(str(path), language=language)
    items = [{"start": segment.start, "end": segment.end, "text": segment.text} for segment in segments]
    return {"available": True, "file": str(path), "model": model, "language": info.language,
            "duration": info.duration, "text": "".join(item["text"] for item in items), "segments": items}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="media", description="办公产物渲染与视觉校验")
    sub = parser.add_subparsers(dest="command", required=True)

    pdf = sub.add_parser("render-pdf")
    pdf.add_argument("file")
    pdf.add_argument("--out", required=True)
    pdf.add_argument("--dpi", type=int, default=110)
    pdf.add_argument("--pages", default="")

    pptx = sub.add_parser("render-pptx")
    pptx.add_argument("file")
    pptx.add_argument("--out", required=True)

    check = sub.add_parser("validate")
    check.add_argument("file")

    ocr_parser = sub.add_parser("ocr")
    ocr_parser.add_argument("file")
    ocr_parser.add_argument("--lang", default="chi_sim+eng")

    asr = sub.add_parser("transcribe")
    asr.add_argument("file")
    asr.add_argument("--model", default="small")
    asr.add_argument("--language", default="zh")

    args = parser.parse_args(argv)
    try:
        if args.command == "render-pdf":
            result = render_pdf(Path(args.file), Path(args.out), args.dpi, args.pages)
        elif args.command == "render-pptx":
            result = render_pptx(Path(args.file), Path(args.out))
        elif args.command == "validate":
            result = validate(Path(args.file))
        elif args.command == "ocr":
            result = ocr(Path(args.file), args.lang)
        else:
            result = transcribe(Path(args.file), args.model, args.language)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        return 1


if __name__ == "__main__":
    sys.exit(main())
