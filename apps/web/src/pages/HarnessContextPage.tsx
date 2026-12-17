import { useEffect, useState } from "react";
import { Button, Input, InputNumber, Select, Switch } from "antd";
import { request, showApiError } from "../api/client";
import {
  decisionTone, HARNESS_API, HarnessPage, JsonText, Panel, StatCards, useHarness, useHarnessWrite,
} from "../components/HarnessKit";
import { ErrorState } from "../components/States";
import { Chip } from "../components/Tone";
import { useCan } from "../lib/can";

const COMPACT_LABEL: Record<string, string> = { hybrid: "混合", micro: "精简", offload: "外置", summarize: "摘要", cliff: "截断" };

export function HarnessContextPage() {
  const can = useCan();
  if (!can("blueprint", "read")) return <div className="page-body"><ErrorState title="没有查看权限" error={new Error("当前角色看不到上下文配置")} /></div>;
  return <ContextView canWrite={can("blueprint", "write")} />;
}

function ContextView({ canWrite }: { canWrite: boolean }) {
  const { data, loading, error, reload } = useHarness<any>(`${HARNESS_API}/context`);
  const { busy, run } = useHarnessWrite();
  const [layers, setLayers] = useState<any[]>([]);
  const [budget, setBudget] = useState<any>({ limit: 64000, soft: 0.7, hard: 0.85, protect_tail: 6, single_tool_output: 20000 });
  const [compactor, setCompactor] = useState<any>({ strategy: "hybrid", strategies: [] });
  const [prompt, setPrompt] = useState("");
  const [preview, setPreview] = useState<any>(null);
  const [previewBusy, setPreviewBusy] = useState(false);

  useEffect(() => {
    if (!data) return;
    setLayers((data.layers ?? []).map((layer: any) => ({ ...layer })));
    setBudget({ ...(data.budget ?? {}) });
    setCompactor({ ...(data.compactor ?? {}) });
    setPreview(null);
  }, [data]);

  const save = async () => {
    const res = await run("save", `${HARNESS_API}/context`, "PUT", {
      layers: layers.map(({ id, title, stable, enabled, content }) => ({ id, title, stable, enabled, content })),
      budget, compactor, prompt,
    }, "上下文配置已保存");
    if (res) {
      setPreview(res);
      reload();
    }
  };

  const runPreview = async () => {
    setPreviewBusy(true);
    try {
      const res = await request<any>(`${HARNESS_API}/context/preview`, {
        method: "POST", body: { prompt },
      });
      setPreview(res);
    } catch (err) {
      showApiError(err);
    } finally {
      setPreviewBusy(false);
    }
  };

  const updateLayer = (index: number, patch: Record<string, unknown>) => {
    setLayers((prev) => prev.map((layer, idx) => (idx === index ? { ...layer, ...patch } : layer)));
  };

  const view = preview ?? data;

  return (
    <HarnessPage
      title="上下文配置"
      description="配置提示词分层、长度上限与压缩方式，可预览一次任务会带上哪些技能与记忆。"
      loading={loading}
      error={error}
      onReload={reload}
      extra={canWrite && <Button size="small" type="primary" loading={busy === "save"} onClick={() => void save()}>保存配置</Button>}
    >
      {!data ? <div className="text-tertiary">加载中…</div> : (
        <div className="page-stack">
          <StatCards items={[
            { label: "当前长度", value: `${view?.total_tokens ?? 0} tokens`, hint: `上限 ${view?.limit ?? budget.limit}` },
            { label: "占用比例", value: `${Math.round(Number(view?.utilization ?? 0) * 100)}%`, hint: `提醒 ${Math.round(Number(budget.soft) * 100)}% · 上限 ${Math.round(Number(budget.hard) * 100)}%` },
            { label: "配置层数", value: layers.length, hint: `启用 ${layers.filter((l) => l.enabled).length} 层` },
            {
              label: "压缩状态", value: <Chip tone={decisionTone(view?.compaction?.needed ? "ask" : "ok")}>{view?.compaction?.needed ? "需要压缩" : "无需压缩"}</Chip>,
              hint: `方式 ${COMPACT_LABEL[compactor.strategy] ?? compactor.strategy}`,
            },
          ]} />

          <Panel title="提示词分层">
            <div className="page-stack" style={{ gap: 10 }}>
              {layers.map((layer, index) => (
                <div key={layer.id ?? index} style={{ border: "1px solid var(--border-1, #eee)", borderRadius: 10, padding: 12 }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 8, flexWrap: "wrap" }}>
                    <span className="mono" style={{ fontSize: 12, fontWeight: 600 }}>{layer.id}</span>
                    <Input
                      size="small" style={{ width: 180 }} value={layer.title} disabled={!canWrite}
                      onChange={(e) => updateLayer(index, { title: e.target.value })} placeholder="层标题"
                    />
                    <Chip tone={layer.stable ? "info" : "neutral"}>{layer.stable ? "稳定层" : "动态层"}</Chip>
                    <span className="text-tertiary" style={{ fontSize: 12 }}>约 {layer.tokens ?? 0} tokens</span>
                    <span style={{ flex: 1 }} />
                    <Switch size="small" checked={Boolean(layer.enabled)} disabled={!canWrite} onChange={(checked) => updateLayer(index, { enabled: checked })} />
                  </div>
                  <Input.TextArea
                    rows={3} value={layer.content ?? ""} disabled={!canWrite}
                    onChange={(e) => updateLayer(index, { content: e.target.value })}
                    placeholder={layer.id === "dynamic" ? "执行时自动填充，无需手动填写" : "该层提示词内容"}
                  />
                </div>
              ))}
            </div>
          </Panel>

          <Panel title="长度上限与压缩">
            <div style={{ display: "grid", gridTemplateColumns: "repeat(5, 1fr)", gap: 12 }}>
              <div>
                <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>上下文上限</div>
                <InputNumber style={{ width: "100%" }} min={1000} step={1000} value={budget.limit} disabled={!canWrite} onChange={(v) => setBudget({ ...budget, limit: Number(v ?? 64000) })} />
              </div>
              <div>
                <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>提醒阈值（0–1）</div>
                <InputNumber style={{ width: "100%" }} min={0.05} max={0.98} step={0.05} value={budget.soft} disabled={!canWrite} onChange={(v) => setBudget({ ...budget, soft: Number(v ?? 0.7) })} />
              </div>
              <div>
                <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>截断阈值（0–1）</div>
                <InputNumber style={{ width: "100%" }} min={0.05} max={0.98} step={0.05} value={budget.hard} disabled={!canWrite} onChange={(v) => setBudget({ ...budget, hard: Number(v ?? 0.85) })} />
              </div>
              <div>
                <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>保护尾部条数</div>
                <InputNumber style={{ width: "100%" }} min={0} value={budget.protect_tail} disabled={!canWrite} onChange={(v) => setBudget({ ...budget, protect_tail: Number(v ?? 6) })} />
              </div>
              <div>
                <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>单次工具输出上限</div>
                <InputNumber style={{ width: "100%" }} min={1000} step={1000} value={budget.single_tool_output} disabled={!canWrite} onChange={(v) => setBudget({ ...budget, single_tool_output: Number(v ?? 20000) })} />
              </div>
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "200px 1fr", gap: 12, marginTop: 12 }}>
              <div>
                <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>压缩策略</div>
                <Select
                  style={{ width: "100%" }} value={compactor.strategy} disabled={!canWrite}
                  options={Object.entries(COMPACT_LABEL).map(([value, label]) => ({ value, label }))}
                  onChange={(strategy) => setCompactor({ ...compactor, strategy })}
                />
              </div>
              <div>
                <div className="text-tertiary" style={{ fontSize: 12, marginBottom: 4 }}>组合策略（逗号分隔）</div>
                <Input
                  value={(compactor.strategies ?? []).join(",")} disabled={!canWrite}
                  onChange={(e) => setCompactor({ ...compactor, strategies: e.target.value.split(",").map((s) => s.trim()).filter(Boolean) })}
                />
              </div>
            </div>
          </Panel>

          <Panel title="效果预览">
            <div className="page-stack" style={{ gap: 10 }}>
              <div style={{ display: "flex", gap: 8 }}>
                <Input value={prompt} onChange={(e) => setPrompt(e.target.value)} placeholder="输入一段任务描述，预览会带上相关记忆" onPressEnter={() => void runPreview()} />
                <Button type="primary" loading={previewBusy} onClick={() => void runPreview()}>预览</Button>
              </div>
              {view && (
                <>
                  <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                    <Chip tone={decisionTone(view.compaction?.needed ? "ask" : "ok")}>
                      {view.total_tokens} / {view.limit} tokens（{Math.round((view.utilization ?? 0) * 100)}%）
                    </Chip>
                    <span className="text-tertiary">提醒阈值 {view.compaction?.soft_at} · 截断阈值 {view.compaction?.hard_at} · 保留末尾 {view.compaction?.protect_tail} 条</span>
                  </div>
                  <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
                    <div>
                      <div className="section-title" style={{ marginBottom: 6 }}>长度构成</div>
                      <JsonText value={view.breakdown ?? {}} maxHeight={160} />
                    </div>
                    <div>
                      <div className="section-title" style={{ marginBottom: 6 }}>带上的技能与记忆</div>
                      <JsonText value={{
                        skills: (view.skills ?? []).map((s: any) => s.name),
                        memory_hits: (view.memory_hits ?? []).map((m: any) => ({ id: m.id, type: m.type, score: m.score, content: String(m.content).slice(0, 80) })),
                      }} maxHeight={160} />
                    </div>
                  </div>
                  <div>
                    <div className="section-title" style={{ marginBottom: 6 }}>最终系统提示词</div>
                    <JsonText value={view.system_text || "（空）"} maxHeight={320} />
                  </div>
                </>
              )}
            </div>
          </Panel>
        </div>
      )}
    </HarnessPage>
  );
}
