const EXT_LANGUAGE: Record<string, string> = {
  js: "javascript",
  mjs: "javascript",
  cjs: "javascript",
  jsx: "javascript",
  ts: "typescript",
  tsx: "typescript",
  json: "json",
  md: "markdown",
  yaml: "yaml",
  yml: "yaml",
  xml: "xml",
  svg: "xml",
  html: "html",
  htm: "html",
  vue: "html",
  css: "css",
  scss: "scss",
  less: "less",
  py: "python",
  java: "java",
  go: "go",
  rs: "rust",
  c: "cpp",
  h: "cpp",
  cpp: "cpp",
  cc: "cpp",
  hpp: "cpp",
  cs: "csharp",
  php: "php",
  rb: "ruby",
  sh: "shell",
  bash: "shell",
  zsh: "shell",
  ps1: "powershell",
  sql: "sql",
  kt: "kotlin",
  swift: "swift",
  ini: "ini",
  toml: "ini",
};

export function languageForFile(name: string): string {
  const extension = name.includes(".") ? (name.split(".").pop() ?? "") : "";
  return EXT_LANGUAGE[extension.toLowerCase()] ?? "plaintext";
}

export function tryFormatJson(text: string): { value: string } | null {
  try {
    return { value: JSON.stringify(JSON.parse(text), null, 2) };
  } catch {
    return null;
  }
}

export function toPrettyJson(value: unknown): string {
  const text = JSON.stringify(value, null, 2);
  return text === undefined ? "" : text;
}
