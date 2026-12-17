import { useState } from "react";
import { Alert, Button, Drawer, Space, Tag, Typography } from "antd";
import { DownloadOutlined, FileOutlined } from "@ant-design/icons";
import { ApiError, requestText } from "../api/client";
import type { Artifact } from "../api/types";
import { languageForFile } from "../lib/code";
import { formatBytes, shortHash } from "../lib/format";
import { FILE_KIND_LABEL, downloadArtifact, fileKind } from "../lib/artifacts";
import { JsonEditor } from "./JsonEditor";

interface Preview {
  artifact: Artifact;
  text?: string;
  error?: ApiError;
}

/** 产物预览抽屉：文本类文件在线查看，二进制文件提示下载。多个入口共用一个实例。 */
export function useArtifactPreview() {
  const [preview, setPreview] = useState<Preview | null>(null);
  const [loading, setLoading] = useState(false);

  const open = async (artifact: Artifact) => {
    setLoading(true);
    try {
      const text = await requestText(artifact.content_url);
      setPreview({ artifact, text });
    } catch (error) {
      if (error instanceof ApiError && error.status === 415) setPreview({ artifact, error });
      else setPreview({ artifact, error: error instanceof ApiError ? error : undefined });
    } finally {
      setLoading(false);
    }
  };
  const close = () => setPreview(null);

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
        <JsonEditor value={preview.text} language={languageForFile(preview.artifact.name)} height="72vh" lineNumbers />
      )}
    </Drawer>
  );

  return { open, close, element, loading, current: preview?.artifact ?? null };
}
