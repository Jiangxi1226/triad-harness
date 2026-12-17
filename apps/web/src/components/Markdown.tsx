import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import DOMPurify from "dompurify";

const STRIP_HTML = { ALLOWED_TAGS: [], ALLOWED_ATTR: [], KEEP_CONTENT: true };

// 事件里的 message 正文是不可信的智能体输出：先去掉所有 HTML 标签，再交给 react-markdown 渲染。
export function sanitizeMarkdown(source: string): string {
  return DOMPurify.sanitize(source, STRIP_HTML);
}

function safeUrl(url: string): string {
  return /^(https?:|mailto:)/i.test(url) ? url : "";
}

const components: Components = {
  a: ({ node, ...props }) => <a {...props} target="_blank" rel="noopener noreferrer" />,
};

export function Markdown({ children }: { children: string }) {
  return (
    <div className="md-body">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components} urlTransform={safeUrl}>
        {sanitizeMarkdown(children)}
      </ReactMarkdown>
    </div>
  );
}
