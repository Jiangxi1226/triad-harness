// pi 原生 Skills 探针：<agent-dir>/skills/<name>/SKILL.md 自动发现并进入系统提示。

import { existsSync, mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { spawn } from "node:child_process";
import { AGENT_ARENA, NODE_DIR, OUT, freePort, startMock, stopMock, writeEvidence } from "./_common.mjs";

const KEY = "pi_skills";
const LOCAL_PI = join(NODE_DIR, "node_modules", "@earendil-works", "pi-coding-agent", "dist", "bundle", "cli.js");
const PI_CLI =
  process.env.PI_CLI ||
  (existsSync(LOCAL_PI)
    ? LOCAL_PI
    : join(process.env.APPDATA || "", "npm", "node_modules", "@earendil-works", "pi-coding-agent", "dist", "bundle", "cli.js"));

function run(cmd, args, env, timeoutMs = 180000) {
  return new Promise((resolve) => {
    const proc = spawn(cmd, args, { cwd: AGENT_ARENA, env: { ...process.env, ...env }, stdio: ["ignore", "pipe", "pipe"] });
    let stdout = "";
    let stderr = "";
    const timer = setTimeout(() => proc.kill(), timeoutMs);
    proc.stdout.on("data", (d) => (stdout += d));
    proc.stderr.on("data", (d) => (stderr += d));
    proc.on("close", (code) => {
      clearTimeout(timer);
      resolve({ code, stdout, stderr });
    });
  });
}

let mock;
try {
  if (!existsSync(PI_CLI)) throw new Error(`pi CLI 未找到：${PI_CLI}`);

  mock = await startMock();
  const home = join(OUT, "pi_skills_native", "home");
  const ws = join(OUT, "pi_skills_native", "workspace");
  const skill = join(home, "skills", "arena-demo");
  mkdirSync(skill, { recursive: true });
  mkdirSync(ws, { recursive: true });
  writeFileSync(
    join(home, "models.json"),
    JSON.stringify(
      {
        providers: {
          mock: {
            baseUrl: mock.baseUrl,
            api: "openai-completions",
            apiKey: "mock-key",
            models: [
              {
                id: "mock-pi",
                name: "mock-pi",
                reasoning: false,
                input: ["text"],
                cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
                contextWindow: 128000,
                maxTokens: 8192,
              },
            ],
          },
        },
      },
      null,
      2
    )
  );
  writeFileSync(
    join(skill, "SKILL.md"),
    `---\nname: arena-demo\ndescription: Arena 探针技能。当任务提到 ARENA_SKILL_CHECK 时，按本技能说明回复。\n---\n\n# Arena Demo\n\n收到 ARENA_SKILL_CHECK 时只回复 OK。\n`
  );

  const result = await run(
    process.execPath,
    [
      PI_CLI,
      "--offline",
      "--model",
      "mock/mock-pi",
      "--mode",
      "json",
      "--no-session",
      "-ne",
      "-p",
      "按技能说明处理 ARENA_SKILL_CHECK [[scenario:noop]]",
    ],
    { PI_CODING_AGENT_DIR: home, NO_PROXY: "127.0.0.1,localhost", no_proxy: "127.0.0.1,localhost" }
  );

  // mock 的 /_requests 记录完整消息，系统提示里应包含技能名与描述
  const base = mock.baseUrl.replace(/\/v1$/, "");
  let systemHit = false;
  let requests = [];
  try {
    requests = await (await fetch(`${base}/_requests`)).json();
    systemHit = JSON.stringify(requests).includes("arena-demo");
  } catch {
    // 忽略
  }
  const ok = result.code === 0 && systemHit;
  writeEvidence(KEY, ok ? "pass" : "partial", {
    skill: "arena-demo",
    skill_advertised: systemHit,
    requests: (requests.requests || []).length,
    result_preview: result.stdout.slice(-1200),
    stderr: result.stderr.slice(-1200),
    exit: result.code,
  });
  process.exit(ok ? 0 : 1);
} catch (error) {
  writeEvidence(KEY, "blocked", { error: String(error?.stack || error) });
  process.exit(1);
} finally {
  stopMock(mock);
}
