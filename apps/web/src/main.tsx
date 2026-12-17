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
import { queryClient } from "./lib/queryClient";
import { useUiStore } from "./stores/ui";
import { buildAntdTheme } from "./theme/antdTheme";
import { paletteOf } from "./theme/tokens";
import "./index.css";

dayjs.locale("zh-cn");

function Root() {
  const mode = useUiStore((state) => state.resolvedTheme);
  return (
    <ConfigProvider locale={zhCN} theme={buildAntdTheme(mode, paletteOf(mode))}>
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
