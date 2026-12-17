import { useEffect } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { useAuthStore } from "./stores/auth";
import { AppShell } from "./components/AppShell";
import { RequireAuth } from "./components/RequireAuth";
import { AdminPage } from "./pages/AdminPage";
import { AuditPage } from "./pages/AuditPage";
import { AutomationsPage } from "./pages/AutomationsPage";
import { ChatPage } from "./pages/ChatPage";
import { ConsolePage } from "./pages/ConsolePage";
import { HarnessConfigPage } from "./pages/HarnessConfigPage";
import { HarnessContextPage } from "./pages/HarnessContextPage";
import { HarnessEvalPage } from "./pages/HarnessEvalPage";
import { HarnessHooksPage } from "./pages/HarnessHooksPage";
import { HarnessMemoryPage } from "./pages/HarnessMemoryPage";
import { HarnessPolicyPage } from "./pages/HarnessPolicyPage";
import { HarnessSandboxPage } from "./pages/HarnessSandboxPage";
import { HarnessSkillsPage } from "./pages/HarnessSkillsPage";
import { HarnessSwarmPage } from "./pages/HarnessSwarmPage";
import { HarnessToolsPage } from "./pages/HarnessToolsPage";
import { InboxPage } from "./pages/InboxPage";
import { LoginPage } from "./pages/LoginPage";
import { RunDetailPage } from "./pages/RunDetailPage";
import { UsagePage } from "./pages/UsagePage";

export default function App() {
  const bootstrap = useAuthStore((state) => state.bootstrap);
  useEffect(() => {
    void bootstrap();
  }, [bootstrap]);

  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route element={<RequireAuth />}>
        <Route element={<AppShell />}>
          <Route path="/console" element={<ConsolePage />} />
          <Route path="/chat" element={<ChatPage />} />
          <Route path="/inbox" element={<InboxPage />} />
          <Route path="/automations" element={<AutomationsPage />} />
          <Route path="/usage" element={<UsagePage />} />
          <Route path="/audit" element={<AuditPage />} />
          <Route path="/admin" element={<AdminPage />} />
          <Route path="/hooks" element={<HarnessHooksPage />} />
          <Route path="/policy" element={<HarnessPolicyPage />} />
          <Route path="/skills" element={<HarnessSkillsPage />} />
          <Route path="/tools" element={<HarnessToolsPage />} />
          <Route path="/sandbox" element={<HarnessSandboxPage />} />
          <Route path="/memory" element={<HarnessMemoryPage />} />
          <Route path="/context" element={<HarnessContextPage />} />
          <Route path="/swarm" element={<HarnessSwarmPage />} />
          <Route path="/eval" element={<HarnessEvalPage />} />
          <Route path="/config" element={<HarnessConfigPage />} />
          <Route path="/runs/:runId" element={<RunDetailPage />} />
        </Route>
      </Route>
      <Route path="*" element={<Navigate to="/console" replace />} />
    </Routes>
  );
}
