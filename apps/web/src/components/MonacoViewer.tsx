import { useEffect, useRef } from "react";
import * as monaco from "monaco-editor/editor/editor.api.js";
// 编辑器功能与语言分词都从本地包加载，不访问 CDN；Monarch 分词在主线程完成，不需要 Worker。
import "monaco-editor/features/register.all.js";
import "monaco-editor/languages/features/json/register.js";
import "monaco-editor/languages/definitions/cpp/register.js";
import "monaco-editor/languages/definitions/csharp/register.js";
import "monaco-editor/languages/definitions/css/register.js";
import "monaco-editor/languages/definitions/go/register.js";
import "monaco-editor/languages/definitions/html/register.js";
import "monaco-editor/languages/definitions/ini/register.js";
import "monaco-editor/languages/definitions/java/register.js";
import "monaco-editor/languages/definitions/javascript/register.js";
import "monaco-editor/languages/definitions/kotlin/register.js";
import "monaco-editor/languages/definitions/less/register.js";
import "monaco-editor/languages/definitions/markdown/register.js";
import "monaco-editor/languages/definitions/php/register.js";
import "monaco-editor/languages/definitions/powershell/register.js";
import "monaco-editor/languages/definitions/python/register.js";
import "monaco-editor/languages/definitions/ruby/register.js";
import "monaco-editor/languages/definitions/rust/register.js";
import "monaco-editor/languages/definitions/scss/register.js";
import "monaco-editor/languages/definitions/shell/register.js";
import "monaco-editor/languages/definitions/sql/register.js";
import "monaco-editor/languages/definitions/swift/register.js";
import "monaco-editor/languages/definitions/typescript/register.js";
import "monaco-editor/languages/definitions/xml/register.js";
import "monaco-editor/languages/definitions/yaml/register.js";
import EditorWorker from "monaco-editor/editor/editor.worker.js?worker";
import JsonWorker from "monaco-editor/languages/features/json/json.worker.js?worker";

// JSON 的语法校验与编辑器的基础服务（链接检测、词高亮等）在 Worker 中运行，按需启动
globalThis.MonacoEnvironment = {
  getWorker(_workerId: string, label: string): Worker {
    return label === "json" ? new JsonWorker() : new EditorWorker();
  },
};

interface MonacoViewerProps {
  value: string;
  language: string;
  height: number | string;
  lineNumbers: boolean;
  readOnly?: boolean;
  onChange?: (value: string) => void;
}

/** 代码 / 文本查看器；默认只读，传入 readOnly={false} 与 onChange 即可在线编辑。 */
export function MonacoViewer({ value, language, height, lineNumbers, readOnly = true, onChange }: MonacoViewerProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const editorRef = useRef<monaco.editor.IStandaloneCodeEditor | null>(null);
  const readOnlyRef = useRef(readOnly);
  const onChangeRef = useRef(onChange);
  readOnlyRef.current = readOnly;
  onChangeRef.current = onChange;

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const model = monaco.editor.createModel(value, language);
    const editor = monaco.editor.create(container, {
      model,
      theme: "vs-light",
      readOnly: readOnlyRef.current,
      domReadOnly: readOnlyRef.current,
      minimap: { enabled: false },
      scrollBeyondLastLine: false,
      fontSize: 12,
      wordWrap: "on",
      automaticLayout: true,
      lineNumbers: lineNumbers ? "on" : "off",
      glyphMargin: false,
      contextmenu: !readOnlyRef.current,
      fixedOverflowWidgets: true,
    });
    editorRef.current = editor;
    const subscription = editor.onDidChangeModelContent(() => {
      if (!readOnlyRef.current) onChangeRef.current?.(editor.getValue());
    });
    return () => {
      subscription.dispose();
      editor.dispose();
      model.dispose();
      editorRef.current = null;
    };
    // value / language 的后续变化在下面的 effect 里同步到已有模型，这里只取初始值
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    editorRef.current?.updateOptions({
      lineNumbers: lineNumbers ? "on" : "off",
      readOnly,
      domReadOnly: readOnly,
      contextmenu: !readOnly,
    });
  }, [lineNumbers, readOnly]);

  useEffect(() => {
    const model = editorRef.current?.getModel();
    if (!model) return;
    if (model.getValue() !== value) model.setValue(value);
    if (model.getLanguageId() !== language) monaco.editor.setModelLanguage(model, language);
  }, [value, language]);

  return <div ref={containerRef} style={{ height, width: "100%" }} />;
}
