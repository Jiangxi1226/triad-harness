import type { ReactNode } from "react";
import { Navigate, Outlet, useLocation } from "react-router-dom";
import { LockOutlined } from "@ant-design/icons";
import { useAuthStore } from "../stores/auth";
import { EmptyState } from "./States";

export function PageLoading({ label = "加载中" }: { label?: string }) {
  return (
    <div className="page-loading" role="status">
      <span className="page-loading-mark brand-gradient" />
      <span>{label}…</span>
    </div>
  );
}

export function RequireAuth() {
  const status = useAuthStore((state) => state.status);
  const location = useLocation();
  if (status === "idle" || status === "loading") return <PageLoading />;
  if (status !== "ready") {
    return <Navigate to="/login" replace state={{ from: `${location.pathname}${location.search}` }} />;
  }
  return <Outlet />;
}

export function RequirePerm({ allow, children }: { allow: boolean; children: ReactNode }) {
  if (!allow) {
    return (
      <EmptyState
        icon={<LockOutlined />}
        title="没有访问权限"
        description="当前角色看不到这个页面。确有需要的话，请联系管理员调整角色。"
      />
    );
  }
  return <>{children}</>;
}
