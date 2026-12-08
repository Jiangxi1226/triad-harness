// pi-web-ui 探针：Vite 构建官方组件并静态服务验证。

import { spawn } from "node:child_process";
import { existsSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { NODE_DIR, freePort, waitHttp, writeEvidence } from "./_common.mjs";

const KEY = "pi_web_ui";
const demo = join(NODE_DIR, "pi_web_ui_demo");
const dist = join(demo, "dist");

function run(cmd, args, opts = {}) {
  return new Promise((resolve) => {
    const proc = spawn(cmd, args, { cwd: NODE_DIR, stdio: ["ignore", "pipe", "pipe"], ...opts });
    let out = "";
    proc.stdout.on("data", (d) => (out += d));
    proc.stderr.on("data", (d) => (out += d));
    proc.on("close", (code) => resolve({ code, out }));
  });
}

let server;
try {
  const vite = join(NODE_DIR, "node_modules", "vite", "bin", "vite.js");
  if (!existsSync(vite)) throw new Error("vite 未安装");
  const build = await run(process.execPath, [vite, "build", "pi_web_ui_demo", "--outDir", "dist", "--emptyOutDir"]);
  if (build.code !== 0) {
    writeEvidence(KEY, "blocked", { stage: "vite-build", output: build.out.slice(-2000) });
    process.exit(1);
  }
  const assets = readdirSync(join(dist, "assets")).map((name) => ({
    name,
    bytes: statSync(join(dist, "assets", name)).size,
  }));
  const port = await freePort();
  server = spawn(process.env.ECO_PY || "python", ["-m", "http.server", String(port), "--directory", dist], {
    stdio: ["ignore", "pipe", "pipe"],
  });
  const ready = await waitHttp(`http://127.0.0.1:${port}/`, 15000);
  const html = ready ? await (await fetch(`http://127.0.0.1:${port}/`)).text() : "";
  const jsBytes = assets.filter((a) => a.name.endsWith(".js")).reduce((n, a) => n + a.bytes, 0);
  const ok = ready && jsBytes > 0 && html.includes("script");
  writeEvidence(KEY, ok ? "pass" : "partial", {
    build: "vite",
    assets,
    js_bytes: jsBytes,
    served: ready,
    index_bytes: html.length,
  });
  process.exit(ok ? 0 : 1);
} catch (error) {
  writeEvidence(KEY, "blocked", { error: String(error?.stack || error) });
  process.exit(1);
} finally {
  if (server) server.kill();
}
