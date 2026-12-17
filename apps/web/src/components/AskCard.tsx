import { useEffect, useState } from "react";
import { Button, Input } from "antd";
import { CheckOutlined, QuestionCircleOutlined, SendOutlined } from "@ant-design/icons";

export interface AskOption {
  id?: string;
  label: string;
}

export interface AskQuestion {
  question: string;
  options: AskOption[];
  multiple?: boolean;
  allow_custom?: boolean;
}

interface Props {
  ask: AskQuestion;
  /** 只有最新一轮的提问可以回答；历史提问只读，避免重复提交 */
  active: boolean;
  /** 已经从后续运行里找到的提交内容：刷新后仍能显示“已提交选择” */
  submittedAnswer?: string | null;
  busy?: boolean;
  onSubmit: (answer: string) => void;
}

/** AI 结构化追问：像 Trae 一样给出单选/多选，提交后作为补充消息自动续跑 */
export function AskCard({ ask, active, submittedAnswer = null, busy = false, onSubmit }: Props) {
  const [selected, setSelected] = useState<string[]>([]);
  const [custom, setCustom] = useState("");
  const [submitted, setSubmitted] = useState<string | null>(submittedAnswer);

  useEffect(() => {
    if (submittedAnswer) setSubmitted(submittedAnswer);
  }, [submittedAnswer]);

  const options = (ask.options ?? []).map((item) => item.label).filter(Boolean);
  const locked = submitted !== null || !active;

  const toggle = (label: string) => {
    if (locked) return;
    setSelected((current) => {
      if (ask.multiple) return current.includes(label) ? current.filter((item) => item !== label) : [...current, label];
      return [label];
    });
  };

  const submit = () => {
    const extra = custom.trim();
    if (locked || (!selected.length && !extra)) return;
    const head = selected.length
      ? `关于「${ask.question}」，我选择：${selected.join("、")}`
      : `关于「${ask.question}」`;
    const answer = [head, extra ? `补充：${extra}` : ""].filter(Boolean).join("\n");
    setSubmitted(answer);
    onSubmit(answer);
  };

  return (
    <div className={`ask-card ${locked && !submitted ? "is-stale" : ""}`}>
      <div className="ask-head">
        <span className="ask-icon">
          <QuestionCircleOutlined />
        </span>
        <div className="ask-head-text">
          <div className="ask-title">{submitted ? "已提交选择" : active ? "需要你确认" : "这条提问已过期"}</div>
          <div className="ask-question">{ask.question}</div>
        </div>
      </div>
      {options.length > 0 && (
        <div className="ask-options">
          {options.map((label) => (
            <button
              key={label}
              type="button"
              className={`ask-option ${selected.includes(label) ? "is-active" : ""}`}
              disabled={locked}
              aria-pressed={selected.includes(label)}
              onClick={() => toggle(label)}
            >
              {selected.includes(label) && <CheckOutlined />}
              <span>{label}</span>
            </button>
          ))}
        </div>
      )}
      {submitted ? (
        <div className="ask-submitted">{submitted}</div>
      ) : active ? (
        <>
          {ask.allow_custom !== false && (
            <Input.TextArea
              rows={2}
              value={custom}
              onChange={(event) => setCustom(event.target.value)}
              placeholder="也可以补充其他内容…"
              aria-label="其他补充"
            />
          )}
          <div className="ask-actions">
            <Button
              type="primary"
              icon={<SendOutlined />}
              loading={busy}
              disabled={!selected.length && !custom.trim()}
              onClick={submit}
            >
              提交并继续
            </Button>
            <span className="text-tertiary">
              {ask.multiple ? "可多选" : "单选"}；提交后会作为新消息自动继续执行
            </span>
          </div>
        </>
      ) : null}
    </div>
  );
}
