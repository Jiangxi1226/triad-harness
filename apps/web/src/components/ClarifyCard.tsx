import { useState } from "react";
import { Button, Input } from "antd";
import { ArrowRightOutlined, BulbOutlined, CloseOutlined, SendOutlined } from "@ant-design/icons";

const DELIVERABLES = ["Excel 表格", "Word 文档", "PPT", "分析结论", "代码/脚本"];

interface Props {
  original: string;
  busy?: boolean;
  onSubmit: (extra: string) => void;
  onSkip: () => void;
  onCancel: () => void;
}

/** 方向模糊时先追问：三个问题就能把「帮我弄一下」变成可执行的任务 */
export function ClarifyCard({ original, busy = false, onSubmit, onSkip, onCancel }: Props) {
  const [deliverable, setDeliverable] = useState("");
  const [content, setContent] = useState("");
  const [audience, setAudience] = useState("");
  const hasInput = !!(deliverable.trim() || content.trim() || audience.trim());

  const submit = () => {
    const lines = [
      deliverable.trim() ? `- 交付物：${deliverable.trim()}` : "",
      content.trim() ? `- 内容/数据：${content.trim()}` : "",
      audience.trim() ? `- 受众与详细程度：${audience.trim()}` : "",
    ].filter(Boolean);
    if (!lines.length) {
      onSkip();
      return;
    }
    onSubmit(lines.join("\n"));
  };

  return (
    <div className="clarify-card">
      <div className="clarify-head">
        <span className="clarify-icon">
          <BulbOutlined />
        </span>
        <div className="clarify-head-text">
          <div className="clarify-title">先确认一下方向</div>
        </div>
        <Button type="text" size="small" icon={<CloseOutlined />} onClick={onCancel} aria-label="关闭追问" />
      </div>
      <div className="clarify-original">{original}</div>
      <div className="clarify-fields">
        <label className="clarify-field">
          <span className="clarify-label">要交付什么？</span>
          <div className="clarify-chips">
            {DELIVERABLES.map((item) => (
              <button
                key={item}
                type="button"
                className={`clarify-chip ${deliverable === item ? "is-active" : ""}`}
                onClick={() => setDeliverable((current) => (current === item ? "" : item))}
              >
                {item}
              </button>
            ))}
          </div>
          <Input
            size="small"
            value={deliverable}
            onChange={(event) => setDeliverable(event.target.value)}
            placeholder="也可以直接写，例如：清洗后的 Excel + 一页结论"
            aria-label="交付物"
          />
        </label>
        <label className="clarify-field">
          <span className="clarify-label">围绕什么内容或数据？</span>
          <Input.TextArea
            rows={2}
            value={content}
            onChange={(event) => setContent(event.target.value)}
            placeholder="例如：工作区里的 sales_dirty.xlsx，按区域汇总环比并标出异常"
            aria-label="内容或数据"
          />
        </label>
        <label className="clarify-field">
          <span className="clarify-label">给谁看、要多详细？</span>
          <Input
            size="small"
            value={audience}
            onChange={(event) => setAudience(event.target.value)}
            placeholder="例如：给部门负责人，一页纸结论"
            aria-label="受众与详细程度"
          />
        </label>
      </div>
      <div className="clarify-actions">
        <Button type="primary" icon={<SendOutlined />} loading={busy} disabled={!hasInput || busy} onClick={submit}>
          补充并发送
        </Button>
        <Button icon={<ArrowRightOutlined />} disabled={busy} onClick={onSkip}>
          仍然直接发送
        </Button>
        <span className="text-tertiary">补充内容会和原需求一起提交</span>
      </div>
    </div>
  );
}
