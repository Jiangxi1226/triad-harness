import { useState } from "react";
import { BulbOutlined, DownOutlined, LoadingOutlined, RightOutlined } from "@ant-design/icons";
import { truncate } from "../lib/format";
import { Markdown } from "./Markdown";

interface Props {
  thoughts: string[];
  live: boolean;
}

/** 思考过程：默认折叠，运行中只显示标题、段数和最新一段预览，可随时展开 */
export function ThinkingBlock({ thoughts, live }: Props) {
  const [open, setOpen] = useState(false);

  if (!thoughts.length) return null;
  const latest = thoughts[thoughts.length - 1] ?? "";
  const toggle = () => {
    setOpen((value) => !value);
  };

  return (
    <div className="msg-row">
      <div className="msg-avatar is-thinking">
        <BulbOutlined />
      </div>
      <div className="msg-body" style={{ flex: 1, maxWidth: "100%" }}>
        <div className="thinking-block">
          <div
            className="thinking-head"
            onClick={toggle}
            role="button"
            tabIndex={0}
            aria-expanded={open}
            onKeyDown={(event) => (event.key === "Enter" || event.key === " ") && toggle()}
          >
            {live ? <LoadingOutlined className="process-live" /> : open ? <DownOutlined /> : <RightOutlined />}
            <span className="thinking-title">{live ? "正在思考" : "思考过程"}</span>
            <span className="thinking-summary">
              {thoughts.length} 段{open ? "" : ` · ${truncate(latest.replace(/\s+/g, " "), 90)}`}
            </span>
            <span className="thinking-toggle">{open ? "收起" : "展开"}</span>
          </div>
          {open && (
            <div className="thinking-body">
              {thoughts.map((text, index) => (
                <div className="thinking-segment" key={`${index}-${text.slice(0, 24)}`}>
                  <Markdown>{text}</Markdown>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
