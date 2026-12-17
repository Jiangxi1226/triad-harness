import { useMemo, useState } from "react";
import { Input, Popover, Tree } from "antd";
import type { DataNode } from "antd/es/tree";
import { DownOutlined, FolderOutlined, SearchOutlined, StarFilled } from "@ant-design/icons";
import type { ModelProfile, ModelsResponse } from "../api/types";

export const PLATFORM_MODEL_ID = "platform";
const UNGROUPED = "未分组";
const DEFAULT_KEY = "__default__";
const GROUP_PREFIX = "group:";
const PLATFORM_GROUP_KEY = "group:__platform__";
const PLATFORM_GROUP = "平台内置";

interface Props {
  models: ModelsResponse | undefined;
  value: string | null;
  onChange: (id: string | null) => void;
  disabled?: boolean;
}

/** 按来源分组（如「百炼 · 默认业务空间」「AITO」）；百炼排最前，其次是 AITO，其余按名称排 */
export function groupModels(models: ModelProfile[]): { name: string; items: ModelProfile[] }[] {
  const groups = new Map<string, ModelProfile[]>();
  for (const item of models) {
    const name = item.group_name?.trim() || UNGROUPED;
    groups.set(name, [...(groups.get(name) ?? []), item]);
  }
  const priority = (name: string) => (name === UNGROUPED ? 9 : name.startsWith("百炼") ? 0 : name === "AITO" ? 1 : 2);
  return Array.from(groups, ([name, items]) => ({
    name,
    items: [...items].sort((a, b) => a.name.localeCompare(b.name, "zh-Hans-CN")),
  })).sort((a, b) => priority(a.name) - priority(b.name) || a.name.localeCompare(b.name, "zh-Hans-CN"));
}

/** 倍率展示：保留两位小数并去掉多余的 0，例如 0.06、0.33、5 */
export function formatFactor(value: number): string {
  const rounded = Math.round(value * 100) / 100;
  return Number.isInteger(rounded) ? rounded.toFixed(0) : String(rounded);
}

/** 模型切换：按来源分成可以展开、收起的目录，搜索按名称或模型 ID 过滤；叶子上的「×0.12」是计费倍率。 */
export function ModelSelect({ models, value, onChange, disabled }: Props) {
  const [open, setOpen] = useState(false);
  const [keyword, setKeyword] = useState("");
  const [expandedKeys, setExpandedKeys] = useState<string[]>([]);

  const enabled = useMemo(() => (models?.models ?? []).filter((item) => item.enabled), [models]);
  const groups = useMemo(() => groupModels(enabled), [enabled]);
  const current = enabled.find((item) => item.id === value) ?? null;
  const platformLabel = models?.platform.label ?? "平台默认";
  const defaultModel = enabled.find((item) => item.id === models?.default_model_id);
  const defaultLabel = defaultModel ? `${defaultModel.name}（默认）` : platformLabel;
  const selectedKey = value === PLATFORM_MODEL_ID ? PLATFORM_MODEL_ID : current?.id ?? DEFAULT_KEY;

  const keywordText = keyword.trim().toLowerCase();
  const visibleGroups = useMemo(() => {
    if (!keywordText) return groups;
    return groups
      .map((group) => ({
        ...group,
        items: group.name.toLowerCase().includes(keywordText) ? group.items : group.items.filter(
          (item) => item.name.toLowerCase().includes(keywordText) || item.model.toLowerCase().includes(keywordText),
        ),
      }))
      .filter((group) => group.items.length > 0);
  }, [groups, keywordText]);

  const toggleGroup = (key: string) => {
    setExpandedKeys((previous) => (previous.includes(key) ? previous.filter((item) => item !== key) : [...previous, key]));
  };

  const leaf = (key: string, name: string, meta: string, factor: number | null, isDefault = false): DataNode => ({
    key,
    isLeaf: true,
    title: (
      <span className="model-leaf">
        <span className="model-leaf-name">
          {name}
          {isDefault && <StarFilled className="model-leaf-star" aria-label="默认" />}
        </span>
        <span className="model-leaf-meta">
          <span className="mono model-leaf-id">{meta}</span>
          {factor !== null && <span className="model-factor">×{formatFactor(factor)}</span>}
        </span>
      </span>
    ),
  });

  const groupNode = (key: string, name: string, items: DataNode[]): DataNode => ({
    key,
    selectable: false,
    title: (
      <span className="model-group-title" onClick={() => toggleGroup(key)}>
        <FolderOutlined className="model-group-icon" />
        <span className="model-group-name">{name}</span>
        <span className="model-group-count">{items.length}</span>
      </span>
    ),
    children: items,
  });

  const treeData: DataNode[] = [];
  if (!keywordText || "跟随默认".includes(keywordText) || defaultLabel.toLowerCase().includes(keywordText)) {
    treeData.push(leaf(DEFAULT_KEY, "跟随默认", defaultLabel, defaultModel?.price_factor ?? null, true));
  }
  for (const group of visibleGroups) {
    treeData.push(groupNode(
      GROUP_PREFIX + group.name,
      group.name,
      group.items.map((item) => leaf(item.id, item.name, item.model, item.price_factor ?? null, item.is_default)),
    ));
  }
  if (
    models?.default_model_id
    && (!keywordText || PLATFORM_GROUP.includes(keywordText) || platformLabel.toLowerCase().includes(keywordText))
  ) {
    treeData.push(groupNode(PLATFORM_GROUP_KEY, PLATFORM_GROUP, [
      leaf(PLATFORM_MODEL_ID, platformLabel, models.platform.model, null),
    ]));
  }

  const onOpenChange = (next: boolean) => {
    setOpen(next);
    if (!next) return;
    setKeyword("");
    // 打开时只展开当前模型所在的目录，其余保持收起
    const currentGroup = groups.find((group) => group.items.some((item) => item.id === value));
    if (currentGroup) setExpandedKeys([GROUP_PREFIX + currentGroup.name]);
    else if (value === PLATFORM_MODEL_ID) setExpandedKeys([PLATFORM_GROUP_KEY]);
    else setExpandedKeys([]);
  };

  const activeExpandedKeys = keywordText
    ? treeData.filter((node) => node.children).map((node) => String(node.key))
    : expandedKeys;

  const triggerLabel = current?.name ?? defaultLabel;
  const triggerFactor = current?.price_factor ?? null;
  const content = (
    <div className="model-picker">
      <Input
        size="small"
        allowClear
        prefix={<SearchOutlined />}
        placeholder="搜索名称或模型 ID"
        value={keyword}
        onChange={(event) => setKeyword(event.target.value)}
        aria-label="搜索模型"
        autoFocus
      />
      <div className="model-picker-list">
        {treeData.length ? (
          <Tree
            blockNode
            treeData={treeData}
            selectedKeys={[selectedKey]}
            expandedKeys={activeExpandedKeys}
            onExpand={(keys) => setExpandedKeys(keys.map(String))}
            onSelect={(keys) => {
              const key = String(keys[0] ?? "");
              if (!key || key.startsWith(GROUP_PREFIX)) return;
              onChange(key === DEFAULT_KEY ? null : key);
              setOpen(false);
            }}
          />
        ) : (
          <div className="model-picker-empty">没有匹配的模型</div>
        )}
      </div>
    </div>
  );

  return (
    <Popover content={content} trigger="click" placement="topLeft" open={open} onOpenChange={onOpenChange} arrow={false}>
      <button type="button" className="model-trigger composer-select" disabled={disabled} aria-label="模型">
        <span className="model-trigger-label">{triggerLabel}</span>
        {triggerFactor !== null && <span className="model-factor">×{formatFactor(triggerFactor)}</span>}
        <DownOutlined className="model-trigger-caret" />
      </button>
    </Popover>
  );
}
