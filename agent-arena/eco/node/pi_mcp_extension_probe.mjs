// pi-mcp-extension 探针：加载第三方 MCP 扩展，真实调用 corp CRM 工具。

import { spawn } from "node:child_process";
import { existsSync, mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { AGENT_ARENA, NODE_DIR, OUT, PY, freePort, startMock, stopMock, waitHttp, writeEvidence } from "./_common.mjs";

const KEY = "pi_mcp_extension";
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
let mcp;
try {
  const extEntry = join(NODE_DIR, "node_modules", "pi-mcp-extension", "src", "index.ts");
  if (!existsSync(extEntry)) throw new Error("pi-mcp-extension 未安装");
  if (!existsSync(PI_CLI)) throw new Error(`pi CLI 未找到：${PI_CLI}`);

  mock = await startMock();
  const mcpPort = await freePort();
  mcp = spawn(PY, ["-m", "corp_mcp"], {
    cwd: AGENT_ARENA,
    env: { ...process.env, CORP_MCP_PORT: String(mcpPort), NO_PROXY: "127.0.0.1,localhost", no_proxy: "127.0.0.1,localhost" },
    stdio: ["ignore", "pipe", "pipe"],
  });
  if (!(await waitHttp(`http://127.0.0.1:${mcpPort}/mcp`, 30000))) throw new Error("corp MCP 未就绪");

  const home = join(OUT, "pi_mcp_ext", "home");
  const ws = join(OUT, "pi_mcp_ext", "workspace");
  mkdirSync(home, { recursive: true });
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
    join(home, "mcp.json"),
    JSON.stringify(
      {
        mcpServers: {
          corp: { transport: "streamable-http", url: `http://127.0.0.1:${mcpPort}/mcp`, lifecycle: "eager" },
        },
      },
      null,
      2
    )
  );
  writeFileSync(join(home, "AGENTS.md"), "# probe\n\n使用 MCP 工具完成任务。\n");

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
      "-e",
      extEntry,
      "-p",
      "请通过 MCP 查询客户 C001 [[scenario:pi_mcp_ext]]",
    ],
    { PI_CODING_AGENT_DIR: home, NO_PROXY: "127.0.0.1,localhost", no_proxy: "127.0.0.1,localhost" }
  );

  const events = [];
  for (const line of result.stdout.split(/\r?\n/)) {
    if (!line.trim().startsWith("{")) continue;
    try {
      events.push(JSON.parse(line));
    } catch {
      // 忽略非 JSON 行
    }
  }
  const toolStarts = events.filter((e) => e.type === "tool_execution_start").map((e) => e.toolName);
  const results = events
    .filter((e) => e.type === "tool_execution_end")
    .map((e) => JSON.stringify(e.result || "").slice(0, 800));
  const hit = results.some((text) => text.includes("华东制造集团"));
  const ok = result.code === 0 && hit;
  writeEvidence(KEY, ok ? "pass" : "partial", {
    extension: "pi-mcp-extension@1.16.8",
    tool_calls: toolStarts,
    result_preview: results.join("\n").slice(0, 1500),
    exit: result.code,
    stderr: result.stderr.slice(-1500),
  });
  process.exit(ok ? 0 : 1);
} catch (error) {
  writeEvidence(KEY, "blocked", { error: String(error?.stack || error) });
  process.exit(1);
} finally {
  stopMock(mock);
  if (mcp) mcp.kill();
}
