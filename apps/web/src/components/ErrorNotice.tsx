import { useMemo } from "react";
import { CloseCircleFilled } from "@ant-design/icons";
import { explainError } from "../lib/errors";

interface Props {
  error: string;
  title?: string;
}

/** 运行失败：默认只显示一句解释，原始报错收进可展开的技术详情 */
export function ErrorNotice({ error, title }: Props) {
  const info = useMemo(() => explainError(error), [error]);
  return (
    <div className="notice-card is-error error-notice">
      <CloseCircleFilled style={{ color: "var(--error)", marginTop: 3 }} />
      <div className="notice-card-body">
        <div className="notice-card-title">{title ?? info.title}</div>
        <div className="notice-card-desc">{info.summary}</div>
        {info.hint && <div className="error-hint">{info.hint}</div>}
        {info.detail && info.detail !== info.summary && (
          <details className="error-details">
            <summary>查看技术详情</summary>
            <pre className="mono">{info.detail}</pre>
          </details>
        )}
      </div>
    </div>
  );
}
