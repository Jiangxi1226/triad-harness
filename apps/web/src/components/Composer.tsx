import { useEffect, useRef, type ClipboardEvent, type KeyboardEvent } from "react";
import { Select, Upload } from "antd";
import {
  ArrowUpOutlined,
  CloseOutlined,
  GlobalOutlined,
  LoadingOutlined,
  PaperClipOutlined,
  ScheduleOutlined,
  StopOutlined,
} from "@ant-design/icons";
import type { ApprovalPolicy, Catalog, ModelsResponse, Session, SessionFile } from "../api/types";
import { formatBytes } from "../lib/format";
import { APPROVAL_POLICY_LABEL } from "../lib/labels";
import { ModelSelect } from "./ModelSelect";

const MAX_INPUT = 20_000;

const APPROVAL_TONE: Record<string, string> = {
  untrusted: "manual",
  "on-request": "auto",
  never: "full",
};
export const DEFAULT_RUNTIME = "openhands";
const IMAGE_TYPES = ["image/png", "image/jpeg", "image/gif", "image/webp"];

function isImageFile(file: SessionFile) {
  return file.content_type.startsWith("image/") || IMAGE_TYPES.includes(file.content_type);
}

interface Props {
  value: string;
  onChange: (value: string) => void;
  onSend: () => void;
  onStop?: () => void;
  stopping?: boolean;
  busy: boolean;
  running: boolean;
  approvalPolicy: ApprovalPolicy;
  onApprovalPolicyChange: (policy: ApprovalPolicy) => void;
  webSearch: boolean;
  onWebSearchChange: (enabled: boolean) => void;
  planMode: boolean;
  onPlanModeChange: (enabled: boolean) => void;
  queuedCount?: number;
  pendingSend?: boolean;
  catalog: Catalog | undefined;
  models: ModelsResponse | undefined;
  modelId: string | null;
  onModelChange: (id: string | null) => void;
  onModelOpen?: () => void;
  session: Session | null;
  mode: "chat" | "task";
  scenario: string;
  onScenarioChange: (scenario: string) => void;
  /** 已导入、还没随运行发出的文件；发出前可以移除 */
  files: SessionFile[];
  onUpload: (file: File) => void;
  uploading: boolean;
  canUpload: boolean;
  onRemoveFile?: (file: SessionFile) => void;
  placeholder?: string;
  autoFocus?: boolean;
}

export function Composer({
  value,
  onChange,
  onSend,
  onStop,
  stopping = false,
  busy,
  running,
  approvalPolicy,
  onApprovalPolicyChange,
  webSearch,
  onWebSearchChange,
  planMode,
  onPlanModeChange,
  queuedCount = 0,
  catalog,
  models,
  modelId,
  onModelChange,
  onModelOpen,
  session,
  mode,
  scenario,
  onScenarioChange,
  files,
  onUpload,
  uploading,
  canUpload,
  onRemoveFile,
  placeholder,
  autoFocus = true,
}: Props) {
  const areaRef = useRef<HTMLTextAreaElement>(null);
  const disabled = busy;
  const showStop = running && !!onStop;
  const images = files.filter(isImageFile);
  const attachments = files.filter((file) => !isImageFile(file));

  useEffect(() => {
    if (autoFocus) areaRef.current?.focus();
  }, [autoFocus, session?.id]);

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
    event.preventDefault();
    if (!disabled && value.trim()) onSend();
  };

  // 粘贴的是文件（复制文件、截图）就直接导入；文字照常粘贴
  const onPaste = (event: ClipboardEvent<HTMLTextAreaElement>) => {
    if (!canUpload) return;
    const pasted = Array.from(event.clipboardData.items ?? [])
      .filter((item) => item.kind === "file")
      .map((item) => item.getAsFile())
      .filter((file): file is File => !!file);
    if (!pasted.length) return;
    event.preventDefault();
    pasted.forEach(onUpload);
  };

  const selects = mode === "task" ? (
    session ? (
      <span className="mode-tag">{scenarioLabel()}</span>
    ) : (
      <Select
        size="small"
        className="composer-select composer-scenario"
        style={{ width: 168, flexShrink: 0 }}
        value={scenario}
        options={(catalog?.scenarios ?? []).map((item) => ({
          value: item.id,
          label: item.title,
        }))}
        onChange={onScenarioChange}
        disabled={disabled}
        aria-label="场景"
        popupMatchSelectWidth={false}
      />
    )
  ) : null;

  function scenarioLabel() {
    return catalog?.scenarios.find((item) => item.id === scenario)?.title ?? scenario;
  }

  return (
    <div className="composer-wrap">
      <div className="composer" role="form" aria-label="输入区">
        {images.length > 0 && (
          <div className="composer-images">
            {images.map((file) => (
              <div key={file.id} className="composer-image" title={`${file.filename} · 将作为图片输入交给模型识别`}>
                {session && <img src={`/v1/sessions/${session.id}/files/${file.id}/content`} alt={file.filename} loading="lazy" />}
                <span className="composer-image-name">{file.filename}</span>
                {onRemoveFile && (
                  <button type="button" className="composer-image-remove" aria-label={`移除 ${file.filename}`} onClick={() => onRemoveFile(file)}>
                    <CloseOutlined />
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
        {attachments.length > 0 && (
          <div className="composer-attachments">
            {attachments.map((file) => (
              <span key={file.id} className="artifact-chip is-attachment" title={`${file.filename} · ${file.content_type} · 下一轮对话时导入工作区`}>
                <PaperClipOutlined />
                {file.filename}
                <span className="text-tertiary">{formatBytes(file.size)}</span>
                <span className="text-tertiary">待导入</span>
                {onRemoveFile && (
                  <CloseOutlined
                    className="attachment-remove"
                    role="button"
                    tabIndex={0}
                    aria-label={`移除 ${file.filename}`}
                    onClick={(event) => {
                      event.stopPropagation();
                      onRemoveFile(file);
                    }}
                    onKeyDown={(event) => event.key === "Enter" && onRemoveFile(file)}
                  />
                )}
              </span>
            ))}
          </div>
        )}
        <textarea
          ref={areaRef}
          value={value}
          rows={1}
          disabled={disabled}
          maxLength={MAX_INPUT}
          onChange={(event) => onChange(event.target.value.slice(0, MAX_INPUT))}
          onKeyDown={onKeyDown}
          onPaste={onPaste}
          placeholder={placeholder ?? (planMode ? "描述目标，先梳理执行计划…" : mode === "task" ? "描述要完成的任务，可以附上参考文件或图片…" : "输入消息…")}
          aria-label="消息内容"
          onInput={(event) => {
            const element = event.currentTarget;
            element.style.height = "auto";
            element.style.height = `${Math.min(element.scrollHeight, 220)}px`;
          }}
        />
        <div className="composer-toolbar">
          <div className="composer-toolbar-start">
            <Select
              size="small"
              className={`composer-select composer-policy is-${APPROVAL_TONE[approvalPolicy] ?? "auto"}`}
              style={{ width: 124, flexShrink: 0 }}
              value={approvalPolicy}
              options={(["untrusted", "on-request", "never"] as ApprovalPolicy[]).map((item) => ({
                value: item,
                label: (
                  <span className={`policy-option is-${APPROVAL_TONE[item] ?? "auto"}`}>
                    <i className="policy-dot" />
                    {APPROVAL_POLICY_LABEL[item] ?? item}
                  </span>
                ),
              }))}
              onChange={onApprovalPolicyChange}
              disabled={disabled}
              aria-label="审批模式"
              popupMatchSelectWidth={false}
            />
            {selects}
            <span className="composer-inline">
              <ModelSelect models={models} value={modelId} onChange={onModelChange} disabled={disabled} onOpen={onModelOpen} />
            </span>
            <button
              type="button"
              className={`composer-toggle composer-toggle-web ${webSearch ? "is-on" : ""}`}
              onClick={() => onWebSearchChange(!webSearch)}
              aria-pressed={webSearch}
              aria-label="联网搜索"
            >
              <GlobalOutlined />
              联网
            </button>
            <button
              type="button"
              className={`composer-toggle composer-toggle-plan ${planMode ? "is-on" : ""}`}
              onClick={() => onPlanModeChange(!planMode)}
              aria-pressed={planMode}
              aria-label="计划模式"
            >
              <ScheduleOutlined />
              Plan
            </button>
          </div>
          <span className="composer-toolbar-spacer" />
          {canUpload && (
            <Upload
              beforeUpload={(file) => {
                onUpload(file);
                return Upload.LIST_IGNORE;
              }}
              fileList={[]}
              showUploadList={false}
              multiple
              disabled={disabled}
            >
              <button type="button" className="icon-button" aria-label="添加附件" disabled={disabled}>
                <PaperClipOutlined />
              </button>
            </Upload>
          )}
          <button
            type="button"
            className={`send-button ${running ? "is-queue" : ""}`}
            onClick={onSend}
            disabled={disabled || !value.trim()}
            aria-label={running ? "加入队列" : "发送"}
          >
            {uploading ? <LoadingOutlined /> : <ArrowUpOutlined />}
            {running && queuedCount > 0 && <span className="send-queue-badge">{queuedCount}</span>}
          </button>
          {showStop && (
            <button type="button" className="send-button is-stop" onClick={onStop} disabled={stopping} aria-label="停止">
              {stopping ? <LoadingOutlined /> : <StopOutlined />}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
