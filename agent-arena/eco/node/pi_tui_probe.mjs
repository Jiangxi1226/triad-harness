// pi-tui 探针：组件差分渲染（无 TTY 环境下调用 render）。

import { Text } from "@earendil-works/pi-tui";
import { writeEvidence } from "./_common.mjs";

const KEY = "pi_tui";
try {
  const text = new Text("Arena TUI probe");
  const rendered = await text.render(40);
  const lines = Array.isArray(rendered) ? rendered : [String(rendered)];
  const joined = lines.join("\n");
  const ok = joined.includes("Arena TUI probe");
  writeEvidence(KEY, ok ? "pass" : "partial", {
    lines,
    line_count: lines.length,
    width: 40,
  });
  process.exit(ok ? 0 : 1);
} catch (error) {
  writeEvidence(KEY, "blocked", { error: String(error?.stack || error) });
  process.exit(1);
}
