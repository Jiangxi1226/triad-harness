// Node 探针公共工具：Mock 启动、HTTP 等待、证据落盘。

import { spawn } from "node:child_process";
import { createServer } from "node:net";
import { existsSync, mkdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

export const NODE_DIR = dirname(fileURLToPath(import.meta.url));
export const AGENT_ARENA = join(NODE_DIR, "..", "..");
export const REPO = join(AGENT_ARENA, "..");
export const OUT = join(REPO, "artifacts", "ecosystem");

function repoPython() {
  if (process.env.ECO_PY) return process.env.ECO_PY;
  const candidates =
    process.platform === "win32"
      ? [join(REPO, ".venv", "Scripts", "python.exe"), "python"]
      : [join(REPO, ".venv", "bin", "python"), "python3", "python"];
  return candidates.find((p) => p === "python" || p === "python3" || existsSync(p)) || "python";
}

export const PY = repoPython();

export function freePort() {
  return new Promise((resolve, reject) => {
    const srv = createServer();
    srv.once("error", reject);
    srv.listen(0, "127.0.0.1", () => {
      const port = srv.address().port;
      srv.close(() => resolve(port));
    });
  });
}

export async function waitHttp(url, timeoutMs = 30000) {
  const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    try {
      const resp = await fetch(url);
      if (resp.status < 500) return true;
    } catch {
      await new Promise((r) => setTimeout(r, 300));
    }
  }
  return false;
}

export async function startMock() {
  const port = await freePort();
  const proc = spawn(PY, ["eco/serve_mock.py"], {
    cwd: AGENT_ARENA,
    env: { ...process.env, ECO_MOCK_PORT: String(port), NO_PROXY: "127.0.0.1,localhost", no_proxy: "127.0.0.1,localhost" },
    stdio: ["ignore", "pipe", "pipe"],
  });
  if (!(await waitHttp(`http://127.0.0.1:${port}/health`, 20000))) {
    proc.kill();
    throw new Error("Mock LLM 未就绪");
  }
  return { port, proc, baseUrl: `http://127.0.0.1:${port}/v1` };
}

export function stopMock(mock) {
  if (mock?.proc) mock.proc.kill();
}

export function writeEvidence(key, status, data) {
  mkdirSync(OUT, { recursive: true });
  const payload = { key, status, ts: new Date().toISOString(), ...data };
  writeFileSync(join(OUT, `${key}.json`), JSON.stringify(payload, null, 2), "utf8");
  return payload;
}

export async function readAll(stream) {
  let text = "";
  for await (const chunk of stream) text += chunk.toString();
  return text;
}
