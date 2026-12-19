import { ApiError, requestBlob, sha256Hex } from "../api/client";
import type { Artifact } from "../api/types";
import { feedback } from "../lib/feedback";
import { conciseErrorMessage } from "../lib/errors";
import { shortHash } from "../lib/format";

function saveBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = name.split("/").pop() || name;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** 下载产物并校验 SHA256：响应头、实际内容与清单三方一致才提示成功。 */
export async function downloadArtifact(artifact: Artifact): Promise<boolean> {
  try {
    const { blob, headers } = await requestBlob(artifact.download_url);
    const headerSha = headers.get("X-Artifact-SHA256");
    const computedSha = await sha256Hex(blob);
    const ok = headerSha === artifact.sha256 && computedSha === artifact.sha256;
    if (ok) feedback.success(`已下载 ${artifact.name}，SHA256 校验通过`);
    else {
      feedback.error(
        `SHA256 校验不一致：响应头 ${shortHash(headerSha, 16)}，实际 ${shortHash(computedSha, 16)}，清单 ${shortHash(artifact.sha256, 16)}。文件仍会下载，请勿直接使用。`,
      );
    }
    saveBlob(blob, artifact.name);
    return ok;
  } catch (error) {
    if (error instanceof ApiError) feedback.error(conciseErrorMessage(error));
    else feedback.error("下载失败，请稍后重试");
    return false;
  }
}

export function fileKind(name: string): string {
  const ext = (name.split(".").pop() ?? "").toLowerCase();
  if (["png", "jpg", "jpeg", "gif", "webp", "svg", "bmp", "ico"].includes(ext)) return "image";
  if (["xlsx", "xls", "csv", "tsv"].includes(ext)) return "sheet";
  if (["docx", "doc"].includes(ext)) return "doc";
  if (["pptx", "ppt"].includes(ext)) return "slides";
  if (ext === "pdf") return "pdf";
  if (["zip", "gz", "tar", "7z", "rar"].includes(ext)) return "archive";
  if (["md", "markdown", "txt"].includes(ext)) return "text";
  return "code";
}

export const FILE_KIND_LABEL: Record<string, string> = {
  image: "图片",
  sheet: "表格",
  doc: "文档",
  slides: "演示文稿",
  pdf: "PDF",
  archive: "压缩包",
  text: "文本",
  code: "代码",
};

/** 最终交付给用户的文档类产物；脚本、图片、压缩包等中间文件单独收起 */
const DELIVERABLE_EXTENSIONS = new Set([
  "docx", "doc", "xlsx", "xls", "csv", "pptx", "ppt", "pdf", "md", "markdown", "txt", "html", "htm",
]);

export function isDeliverableArtifact(artifact: Artifact): boolean {
  if (artifact.name === "inbox" || artifact.name.startsWith("inbox/")) return false;
  const ext = (artifact.name.split(".").pop() ?? "").toLowerCase();
  return DELIVERABLE_EXTENSIONS.has(ext);
}

/** 支持在线编辑并回写的文本类产物（等价轻量在线可编辑预览）；Office/PDF 仍走下载或 Agent 修改 */
const EDITABLE_EXTENSIONS = new Set(["txt", "md", "markdown", "json", "csv", "tsv"]);

export function isEditableArtifact(artifact: Artifact): boolean {
  const ext = (artifact.name.split(".").pop() ?? "").toLowerCase();
  return EDITABLE_EXTENSIONS.has(ext);
}
