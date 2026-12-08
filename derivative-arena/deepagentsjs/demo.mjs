import { ChatOpenAI } from "@langchain/openai";
import { createDeepAgent } from "deepagents";
import { tool } from "langchain";
import { z } from "zod";

const baseURL = process.env.MOCK_BASE || "http://127.0.0.1:8799/v1";

const model = new ChatOpenAI({
  model: "mock-deep",
  apiKey: "mock",
  temperature: 0,
  configuration: { baseURL },
  maxRetries: 0,
});

const crm = tool(
  async ({ customer_id }) => `客户 ${customer_id}：华东制造集团（KA）`,
  {
    name: "crm_get_customer",
    description: "查询企业 CRM 客户主数据",
    schema: z.object({ customer_id: z.string() }),
  },
);

const agent = createDeepAgent({
  model,
  tools: [crm],
  systemPrompt: "你是企业工具接入测试助手。必须先调用 crm_get_customer。",
});

const result = await agent.invoke({
  messages: [
    {
      role: "user",
      content: "查询客户 C001。[[scenario:tools_probe]]",
    },
  ],
});

const messages = result.messages || [];
const toolMessages = messages.filter((m) => m.getType?.() === "tool" || m.type === "tool");
const final = messages.at(-1);
const content =
  typeof final?.content === "string"
    ? final.content
    : JSON.stringify(final?.content ?? "", null, 2);

console.log(
  JSON.stringify(
    {
      runtime: "deepagentsjs",
      message_count: messages.length,
      tool_messages: toolMessages.length,
      tool_evidence: toolMessages.map((m) => String(m.content)).slice(0, 2),
      final: content,
    },
    null,
    2,
  ),
);
