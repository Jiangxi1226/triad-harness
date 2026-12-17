import { useCallback } from "react";
import { useAuthStore } from "../stores/auth";
import type { Permissions } from "../api/types";

// permissions 形如 { "<role>": ["<obj>:<act>", ...] }（规则来自后端 rbac.ROLE_POLICIES，管理员为 ".*:^.*$"），按当前角色取规则后做正则匹配。
export function can(
  permissions: Permissions | null | undefined,
  role: string | null | undefined,
  obj: string,
  act: string,
): boolean {
  if (!permissions || !role) return false;
  return (permissions[role] ?? []).some((rule) => {
    const separator = rule.indexOf(":");
    if (separator <= 0) return false;
    try {
      return new RegExp(rule.slice(0, separator)).test(obj) && new RegExp(rule.slice(separator + 1)).test(act);
    } catch {
      return false;
    }
  });
}

export function useCan() {
  const permissions = useAuthStore((state) => state.permissions);
  const role = useAuthStore((state) => state.user?.role);
  return useCallback((obj: string, act: string) => can(permissions, role, obj, act), [permissions, role]);
}

/** 各角色可见的页面模块：治理与分析类模块只对管理员开放 */
export const ROLE_MODULES: Record<string, readonly string[]> = {
  admin: [
    "/console", "/chat", "/inbox", "/automations", "/usage",
    "/hooks", "/policy", "/sandbox", "/tools", "/skills", "/memory", "/context", "/swarm", "/eval", "/config",
    "/audit", "/admin",
  ],
  approver: ["/console", "/chat", "/inbox", "/automations", "/usage", "/audit"],
  member: ["/console", "/chat", "/automations", "/usage"],
  viewer: ["/console", "/chat", "/usage"],
};

export function canSeeModule(role: string | null | undefined, module: string): boolean {
  if (!role) return false;
  return (ROLE_MODULES[role] ?? []).includes(module);
}
