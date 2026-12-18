import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { QueryClientProvider } from "@tanstack/react-query";
import { App as AntdApp, ConfigProvider } from "antd";
import zhCN from "antd/locale/zh_CN";
import dayjs from "dayjs";
import "dayjs/locale/zh-cn";
import "antd/dist/reset.css";
import App from "./App";
import { FeedbackBridge } from "./components/FeedbackBridge";
import { useMediaQuery } from "./hooks/useMediaQuery";
import { queryClient } from "./lib/queryClient";
import { useUiStore } from "./stores/ui";
import { buildAntdTheme } from "./theme/antdTheme";
import { paletteOf } from "./theme/tokens";
import "./index.css";

dayjs.locale("zh-cn");

/** 中等宽度或低高度窗口（含高缩放比例）使用紧凑的 antd 尺寸，与 index.css 的流体样式保持一致。 */
const COMPACT_QUERY = "(max-width: 1180px), (max-height: 760px)";

function Root() {
  const mode = useUiStore((state) => state.resolvedTheme);
  const compact = useMediaQuery(COMPACT_QUERY);
  return (
    <ConfigProvider locale={zhCN} theme={buildAntdTheme(mode, paletteOf(mode), compact)}>
      <AntdApp>
        <QueryClientProvider client={queryClient}>
          <BrowserRouter>
            <FeedbackBridge />
            <App />
          </BrowserRouter>
        </QueryClientProvider>
      </AntdApp>
    </ConfigProvider>
  );
}

ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(
  <React.StrictMode>
    <Root />
  </React.StrictMode>,
);
