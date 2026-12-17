import { App as AntdApp } from "antd";
import { useEffect } from "react";
import { feedback } from "../lib/feedback";

export function FeedbackBridge() {
  const { message } = AntdApp.useApp();
  useEffect(() => {
    feedback.bind(message);
  }, [message]);
  return null;
}
