// pi-extensions 聚合探针：盘点 26 个扩展并实际加载 pi-web-access。

import { spawn } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { AGENT_ARENA, NODE_DIR, OUT, startMock, stopMock, writeEvidence } from "./_common.mjs";

const KEY = "herbertgao_ext";
const PI_CLI =
  process.env.PI_CLI ||
  join(process.env.APPDATA || "", "npm", "node_modules", "@earendil-works", "pi-coding-agent", "dist", "bundle", "cli.js");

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
  const pkg = join(NODE_DIR, "node_modules", "@herbertgao", "pi-extensions");
  const manifest = JSON.parse(readFileSync(join(pkg, "package.json"), "utf8"));
  const extensions = manifest?.pi?.extensions || [];
  const skills = manifest?.pi?.skills || [];
  const webAccess = join(pkg, "node_modules", "pi-web-access", "dist");
  if (!existsSync(webAccess)) throw new Error("pi-web-access 未随聚合包安装");

  mock = await startMock();
  const home = join(OUT, "herbertgao", "home");
  const ws = join(OUT, "herbertgao", "workspace");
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

  const result = await run(
    process.execPath,
    [PI_CLI, "--offline", "--model", "mock/mock-pi", "--mode", "json", "--no-session", "-ne", "-e", webAccess, "-p", "只回复 OK [[scenario:noop]]"],
    { PI_CODING_AGENT_DIR: home, NO_PROXY: "127.0.0.1,localhost", no_proxy: "127.0.0.1,localhost" }
  );
  const text = result.stdout.match(/"text"\s*:\s*"([^"]*)"/g)?.join(" ") || "";
  const ok = result.code === 0 && text.includes("OK");
  writeEvidence(KEY, ok ? "pass" : "partial", {
    package: `${manifest.name}@${manifest.version}`,
    extension_count: extensions.length,
    skill_count: skills.length,
    extensions: extensions,
    loaded_probe: "pi-web-access",
    exit: result.code,
    reply_match: text.slice(0, 500),
    stderr: result.stderr.slice(-1200),
  });
  process.exit(ok ? 0 : 1);
} catch (error) {
  writeEvidence(KEY, "blocked", { error: String(error?.stack || error) });
  process.exit(1);
} finally {
  stopMock(mock);
}
