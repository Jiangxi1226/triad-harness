import type { ReactNode } from "react";
import { Button } from "antd";
import { ReloadOutlined } from "@ant-design/icons";
import { ApiError } from "../api/client";

export function ErrorState({ title, error, onRetry, compact = false }: { title: string; error: unknown; onRetry?: () => void; compact?: boolean }) {
  const detail =
    error instanceof ApiError
      ? `${error.message}（请求 ID：${error.requestId ?? "-"}）`
      : error instanceof Error
        ? error.message
        : undefined;
  return (
    <div className={`error-state ${compact ? "is-compact" : ""}`} role="alert">
      <div className="error-state-mark">!</div>
      <div className="error-state-body">
        <div className="error-state-title">{title}</div>
        {detail && <div className="error-state-detail">{detail}</div>}
      </div>
      {onRetry && (
        <Button size="small" icon={<ReloadOutlined />} onClick={onRetry}>
          重试
        </Button>
      )}
    </div>
  );
}

export function EmptyState({ icon, title, description, action, compact = false }: { icon?: ReactNode; title: string; description?: ReactNode; action?: ReactNode; compact?: boolean }) {
  return (
    <div className={`empty-state ${compact ? "is-compact" : ""}`}>
      {icon && <div className="empty-state-icon">{icon}</div>}
      <div className="empty-state-title">{title}</div>
      {description && <div className="empty-state-desc">{description}</div>}
      {action && <div className="empty-state-action">{action}</div>}
    </div>
  );
}

export function PageHeader({ title, extra }: { title: ReactNode; description?: ReactNode; extra?: ReactNode }) {
  return (
    <header className="page-header anim-fade-up">
      <div className="page-header-text">
        <h1>{title}</h1>
      </div>
      {extra && <div className="page-header-extra">{extra}</div>}
    </header>
  );
}
