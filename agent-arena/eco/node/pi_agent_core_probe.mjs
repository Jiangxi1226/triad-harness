// pi-agent-core 探针：自建 Agent 循环 + 事件流 + Mock 模型。

import { Agent } from "@earendil-works/pi-agent-core";
import { createModels, createProvider } from "@earendil-works/pi-ai";
import { openAICompletionsApi } from "@earendil-works/pi-ai/api/openai-completions.lazy";
import { startMock, stopMock, writeEvidence } from "./_common.mjs";

const KEY = "pi_agent_core";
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

  let text = "";
  const events = [];
  const agent = new Agent({
    initialState: { systemPrompt: "You are a probe.", model },
    streamFn: models.streamSimple.bind(models),
  });
  agent.subscribe((event) => {
    events.push(event.type);
    if (event.type === "message_update" && event.assistantMessageEvent?.type === "text_delta") {
      text += event.assistantMessageEvent.delta;
    }
  });
  await agent.prompt("只回复 OK [[scenario:noop]]");
  const ok = text.includes("OK");
  writeEvidence(KEY, ok ? "pass" : "partial", {
    reply: text,
    event_count: events.length,
    events: [...new Set(events)],
  });
  process.exit(ok ? 0 : 1);
} catch (error) {
  writeEvidence(KEY, "blocked", { error: String(error?.stack || error) });
  process.exit(1);
} finally {
  stopMock(mock);
}
