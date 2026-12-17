/** 需求是否过于笼统：是的话先向用户追问，而不是直接开跑。 */

const SOCIAL = /^(你好|您好|hi|hello|在吗|在么|谢谢|多谢|早上好|下午好|晚上好)(呀|啊|哈|哦)?[。.!！?？]*$/i;
const CONTINUATION = /^(继续|接着|好的|可以|行|开始|执行|嗯+|ok|okay|谢谢|好|收到)(吧|呀|啊)?[。.!！?？]*$/i;
const VAGUE_ONLY = /^(帮我|帮忙|请)?\s*(优化|处理|整理|弄|搞|做|写|分析|看看|改|设计|生成|制作)(一下|下|个|份)?[。.!！?？]*$/;
const VAGUE_WORDS = /(随便|你看着办|看着弄|看着写|都行|差不多|简单弄|搞一下|弄一下|处理一下)/;
const SPECIFIC = /(xlsx|excel|word|docx|ppt|pptx|pdf|表格|文档|报告|方案|代码|脚本|测试|邮件|名单|数据|客户|预算|销售|合同|招标|周报|汇报|图表|网页|网站|游戏|工具|程序|接口|页面|文件|\d)/i;

export interface ClarifyContext {
  /** 已经带了附件时不再追问：文件本身就是方向 */
  hasFiles: boolean;
  /** 会话里的后续追问不轻易打断 */
  isFirstRun: boolean;
}

export function shouldClarify(text: string, context: ClarifyContext): boolean {
  const value = text.trim();
  if (!value || context.hasFiles) return false;
  if (SOCIAL.test(value) || CONTINUATION.test(value)) return false;
  // 只拦截极短、纯笼统的输入；其余交给 AI 自己决定直接回答还是用 ask_user 给选项
  if (VAGUE_ONLY.test(value) || VAGUE_WORDS.test(value)) return true;
  if (value.length <= 4 && !SPECIFIC.test(value)) return true;
  return false;
}
