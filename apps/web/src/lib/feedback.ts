import { message as staticMessage } from "antd";
import type { MessageInstance } from "antd/es/message/interface";

let instance: MessageInstance | null = null;

export const feedback = {
  bind(api: MessageInstance) {
    instance = api;
  },
  success(content: string) {
    (instance ?? staticMessage).success(content);
  },
  error(content: string) {
    (instance ?? staticMessage).error(content);
  },
  info(content: string) {
    (instance ?? staticMessage).info(content);
  },
};
