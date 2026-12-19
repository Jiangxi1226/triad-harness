import { useState } from "react";
import { Alert, Button, Drawer, Space, Tag, Typography } from "antd";
import { DownloadOutlined, EditOutlined, FileOutlined, SaveOutlined } from "@ant-design/icons";
import { ApiError, request, requestText } from "../api/client";
import type { Artifact } from "../api/types";
import { languageForFile } from "../lib/code";
import { conciseErrorMessage } from "../lib/errors";
import { feedback } from "../lib/feedback";
import { formatBytes, shortHash } from "../lib/format";
import { FILE_KIND_LABEL, downloadArtifact, fileKind, isEditableArtifact } from "../lib/artifacts";
import { JsonEditor } from "./JsonEditor";

interface Preview {
  artifact: Artifact;
  text?: string;
  error?: ApiError;
}

/** 产物预览抽屉：文本类文件在线查看与编辑回写，二进制文件提示下载。多个入口共用一个实例。 */
export function useArtifactPreview() {
  const [preview, setPreview] = useState<Preview | null>(null);
  const [loading, setLoading] = useState(false);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [saving, setSaving] = useState(false);

  const open = async (artifact: Artifact) => {
    setLoading(true);
    setEditing(false);
    try {
      const text = await requestText(artifact.content_url);
      setPreview({ artifact, text });
      setDraft(text);
    } catch (error) {
      if (error instanceof ApiError && error.status === 415) setPreview({ artifact, error });
      else setPreview({ artifact, error: error instanceof ApiError ? error : undefined });
    } finally {
      setLoading(false);
    }
  };
  const close = () => {
    setPreview(null);
    setEditing(false);
  };

  const editable = Boolean(preview && preview.text !== undefined && !preview.error && isEditableArtifact(preview.artifact));

  const startEdit = () => {
    if (!preview?.text && preview?.text !== "") return;
    setDraft(preview.text ?? "");
    setEditing(true);
  };

  const cancelEdit = () => {
    setDraft(preview?.text ?? "");
    setEditing(false);
  };

  const saveEdit = async () => {
    if (!preview) return;
    setSaving(true);
    try {
      const result = await request<{ artifact: Artifact; edited: boolean }>(preview.artifact.content_url, {
        method: "PUT",
        body: { content: draft },
      });
      setPreview({ artifact: result.artifact, text: draft });
      setEditing(false);
      feedback.success("已保存修改并更新产物 SHA256");
    } catch (error) {
      feedback.error(error instanceof ApiError ? conciseErrorMessage(error) : "保存失败，请稍后重试");
    } finally {
      setSaving(false);
    }
  };

  const element = (
    <Drawer
      title={
        preview && (
          <Space size={8}>
            <FileOutlined />
            <span className="truncate" style={{ maxWidth: 480 }}>
              {preview.artifact.name}
            </span>
            <Tag style={{ marginInlineEnd: 0 }}>{FILE_KIND_LABEL[fileKind(preview.artifact.name)]}</Tag>
            {editing && <Tag color="processing">在线编辑中</Tag>}
          </Space>
        )
      }
      width={880}
      open={preview !== null}
      onClose={close}
      destroyOnHidden
      extra={
        preview && (
          <Space size={12}>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {formatBytes(preview.artifact.size)} · SHA256 {shortHash(preview.artifact.sha256, 12)}
            </Typography.Text>
            {editable && !editing && (
              <Button icon={<EditOutlined />} onClick={startEdit} disabled={saving}>
                在线编辑
              </Button>
            )}
            {editing && (
              <>
                <Button onClick={cancelEdit} disabled={saving}>
                  取消
                </Button>
                <Button type="primary" icon={<SaveOutlined />} loading={saving} onClick={() => void saveEdit()}>
                  保存
                </Button>
              </>
            )}
            <Button icon={<DownloadOutlined />} onClick={() => void downloadArtifact(preview.artifact)}>
              下载
            </Button>
          </Space>
        )
      }
    >
      {preview?.error && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 12 }}
          message="这个文件不支持在线预览"
          description={preview.error.status === 415 ? "二进制文件请下载后用对应的软件打开。" : preview.error.message}
          action={
            <Button icon={<DownloadOutlined />} onClick={() => void downloadArtifact(preview.artifact)}>
              下载文件
            </Button>
          }
        />
      )}
      {preview?.text !== undefined && (
        <JsonEditor
          value={editing ? draft : preview.text}
          language={languageForFile(preview.artifact.name)}
          height="72vh"
          lineNumbers
          readOnly={!editing}
          onChange={editing ? setDraft : undefined}
        />
      )}
    </Drawer>
  );

  return { open, close, element, loading, current: preview?.artifact ?? null };
}
