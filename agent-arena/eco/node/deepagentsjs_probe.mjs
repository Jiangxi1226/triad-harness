// deepagentsjs 探针：Node 版 createDeepAgent + LangChain OpenAI 兼容模型。

import { ChatOpenAI } from "@langchain/openai";
import { createDeepAgent } from "deepagents";
import { startMock, stopMock, writeEvidence } from "./_common.mjs";

const KEY = "deepagentsjs";
let mock;
try {
  mock = await startMock();
  const model = new ChatOpenAI({
    model: "mock-deep",
    apiKey: "mock-key",
    configuration: { baseURL: mock.baseUrl },
    temperature: 0,
  });
  const agent = createDeepAgent({ model });
  const result = await agent.invoke({
    messages: [{ role: "user", content: "只回复 OK [[scenario:noop]]" }],
  });
  const messages = result.messages || [];
  const replies = messages
    .filter((m) => m.getType?.() === "ai" || m.constructor?.name === "AIMessage")
    .map((m) => (typeof m.content === "string" ? m.content : JSON.stringify(m.content)));
  const text = replies.join("\n");
  const ok = text.includes("OK");
  writeEvidence(KEY, ok ? "pass" : "partial", {
    runtime: "deepagentsjs",
    message_count: messages.length,
    reply: text.slice(0, 800),
  });
  process.exit(ok ? 0 : 1);
} catch (error) {
  writeEvidence(KEY, "blocked", { error: String(error?.stack || error) });
  process.exit(1);
} finally {
  stopMock(mock);
}
