import { Component, lazy, Suspense, useState, type ErrorInfo, type ReactNode } from "react";
import { Button, Spin } from "antd";

interface JsonEditorProps {
  value: string;
  language?: string;
  height?: number | string;
  lineNumbers?: boolean;
  readOnly?: boolean;
  onChange?: (value: string) => void;
}

// Monaco 体积较大，只在打开预览时才需要：按需加载，不进首屏
const MonacoViewer = lazy(async () => {
  const module = await import("./MonacoViewer");
  return { default: module.MonacoViewer };
});

interface LazyBoundaryProps {
  resetKey: string;
  fallback: ReactNode;
  children: ReactNode;
}

/** 懒加载失败（例如发布后旧分片已被替换）时退回降级视图，不让整页白屏。 */
class LazyBoundary extends Component<LazyBoundaryProps, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("代码查看器加载失败", error, info.componentStack);
  }

  componentDidUpdate(prev: LazyBoundaryProps) {
    // 切换到别的文件时自动重试，不必手动点「重试」
    if (this.state.failed && prev.resetKey !== this.props.resetKey) this.setState({ failed: false });
  }

  render() {
    return this.state.failed ? this.props.fallback : this.props.children;
  }
}

export function JsonEditor({ value, language = "plaintext", height = 260, lineNumbers = false, readOnly = true, onChange }: JsonEditorProps) {
  const [attempt, setAttempt] = useState(0);
  const plain = (
    <div style={{ height, overflow: "auto", border: "1px solid #d9d9d9", borderRadius: 6 }}>
      <div style={{ padding: "4px 12px", fontSize: 12, color: "#8c8c8c", borderBottom: "1px solid #f0f0f0" }}>
        代码查看器加载失败，已按纯文本显示。
        <Button type="link" size="small" style={{ padding: "0 0 0 8px", height: "auto" }} onClick={() => setAttempt((n) => n + 1)}>
          重试
        </Button>
      </div>
      <pre style={{ margin: 0, padding: 12, fontSize: 12, whiteSpace: "pre-wrap", wordBreak: "break-all" }}>{value}</pre>
    </div>
  );
  return (
    <LazyBoundary key={attempt} resetKey={value} fallback={plain}>
      <Suspense fallback={<Spin style={{ display: "block", padding: 24 }} />}>
        <MonacoViewer value={value} language={language} height={height} lineNumbers={lineNumbers} readOnly={readOnly} onChange={onChange} />
      </Suspense>
    </LazyBoundary>
  );
}
