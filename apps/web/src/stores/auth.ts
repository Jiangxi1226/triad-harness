import { create } from "zustand";
import { request, setCsrfToken, onUnauthorized } from "../api/client";
import type { LoginResponse, MeResponse, Permissions, User } from "../api/types";
import { queryClient } from "../lib/queryClient";

export type AuthStatus = "idle" | "loading" | "ready" | "anonymous";

interface AuthState {
  user: User | null;
  permissions: Permissions | null;
  status: AuthStatus;
  bootstrap: () => Promise<void>;
  login: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  switchTenant: (tenantId: string) => Promise<void>;
  clear: () => void;
}

function applyPayload(payload: { csrf_token?: string | null }) {
  setCsrfToken(payload.csrf_token || null);
}

async function loadMe(): Promise<MeResponse> {
  const me = await request<MeResponse>("/v1/auth/me");
  applyPayload(me);
  return me;
}

export const useAuthStore = create<AuthState>()((set, get) => ({
  user: null,
  permissions: null,
  status: "idle",

  bootstrap: async () => {
    if (get().status !== "idle") return;
    set({ status: "loading" });
    try {
      const me = await loadMe();
      set({ user: me.user, permissions: me.permissions, status: "ready" });
    } catch {
      setCsrfToken(null);
      set({ user: null, permissions: null, status: "anonymous" });
    }
  },

  login: async (email, password) => {
    const body: Record<string, string> = { email, password };
    const loginResponse = await request<LoginResponse>("/v1/auth/login", { method: "POST", body });
    applyPayload(loginResponse);
    const me = await request<MeResponse>("/v1/auth/me");
    applyPayload(me);
    set({ user: me.user, permissions: me.permissions, status: "ready" });
  },

  logout: async () => {
    try {
      await request<{ ok: boolean }>("/v1/auth/logout", { method: "POST" });
    } finally {
      setCsrfToken(null);
      queryClient.clear();
      set({ user: null, permissions: null, status: "anonymous" });
    }
  },

  switchTenant: async (tenantId) => {
    const switched = await request<LoginResponse>("/v1/auth/switch-tenant", {
      method: "POST",
      body: { tenant_id: tenantId },
    });
    applyPayload(switched);
    const me = await loadMe();
    queryClient.clear();
    set({ user: me.user, permissions: me.permissions, status: "ready" });
  },

  clear: () => {
    setCsrfToken(null);
    queryClient.clear();
    set({ user: null, permissions: null, status: "anonymous" });
  },
}));

onUnauthorized(() => {
  useAuthStore.getState().clear();
});
