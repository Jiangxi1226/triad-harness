// Pi Durable 探针：MemoryStorage 持久化 harness 提交/等待/提交答案。

import { createModels, createProvider } from "@earendil-works/pi-ai";
import { openAICompletionsApi } from "@earendil-works/pi-ai/api/openai-completions.lazy";
import { BACKGROUND_CONTEXT } from "@earendil-works/chord/context";
import { AssistantEntry, Harness, MemoryStorage, createRegistry } from "@earendil-works/pi-durable";
import { startMock, stopMock, writeEvidence } from "./_common.mjs";

const KEY = "pi_durable";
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
  const harness = await Harness.open(new MemoryStorage(), { models, registry: createRegistry() }, BACKGROUND_CONTEXT);
  const root = await harness.root(BACKGROUND_CONTEXT, {
    agent: { model: { provider: "arenamock", modelId: "mock-pi" } },
  });
  const submission = await root.submit({ type: "input", content: "只回复 OK [[scenario:noop]]" }, BACKGROUND_CONTEXT);
  const settled = await submission.wait(BACKGROUND_CONTEXT);
  const committed = await root.commit(
    (tx) => tx.entry(AssistantEntry, settled.answer),
    BACKGROUND_CONTEXT
  );
  const blob = JSON.stringify({ settled, committed }, (key, value) =>
    typeof value === "bigint" ? value.toString() : value
  );
  const ok = settled.status === "done" && blob.includes("OK");
  writeEvidence(KEY, ok ? "pass" : "partial", {
    package: "@earendil-works/pi-durable@1.6.0",
    storage: "MemoryStorage",
    settled_status: settled.status,
    answer_preview: blob.slice(0, 1500),
  });
  await harness.close?.(BACKGROUND_CONTEXT);
  process.exit(ok ? 0 : 1);
} catch (error) {
  writeEvidence(KEY, "blocked", { error: String(error?.stack || error) });
  process.exit(1);
} finally {
  stopMock(mock);
}
