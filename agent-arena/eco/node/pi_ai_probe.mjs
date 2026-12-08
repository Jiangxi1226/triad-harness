// pi-ai 探针：自定义 OpenAI 兼容 provider + 统一流式/非流式调用。

import { createModels, createProvider } from "@earendil-works/pi-ai";
import { openAICompletionsApi } from "@earendil-works/pi-ai/api/openai-completions.lazy";
import { startMock, stopMock, writeEvidence } from "./_common.mjs";

const KEY = "pi_ai";
let mock;
try {
  mock = await startMock();
  const model = {
    id: "mock-pi",
    name: "mock-pi",
    api: "openai-completions",
    provider: "arenamock",
    baseUrl: mock.baseUrl,
    reasoning: false,
    input: ["text"],
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    contextWindow: 128000,
    maxTokens: 8192,
  };
  const provider = createProvider({
    id: "arenamock",
    name: "Arena Mock",
    baseUrl: mock.baseUrl,
    auth: { apiKey: { name: "Arena Mock", resolve: async () => ({ auth: { apiKey: "mock-key" } }) } },
    models: [model],
    api: openAICompletionsApi(),
  });
  const models = createModels();
  models.setProvider(provider);
  const found = models.getModel("arenamock", "mock-pi");
  const context = {
    systemPrompt: "You are a probe.",
    messages: [{ role: "user", content: "只回复 OK [[scenario:noop]]", timestamp: Date.now() }],
  };
  const result = await models.complete(found, context);
  const text = (result.content || []).filter((b) => b.type === "text").map((b) => b.text).join("");
  const ok = text.includes("OK") && result.stopReason !== "error";
  writeEvidence(KEY, ok ? "pass" : "partial", {
    provider: "arenamock",
    model: "mock-pi",
    reply: text,
    stop_reason: result.stopReason,
    usage: result.usage,
  });
  process.exit(ok ? 0 : 1);
} catch (error) {
  writeEvidence(KEY, "blocked", { error: String(error?.stack || error) });
  process.exit(1);
} finally {
  stopMock(mock);
}
