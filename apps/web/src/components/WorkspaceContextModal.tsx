import { useEffect, useState } from "react";
import { Alert, Button, Input, Modal, Tabs, Tag } from "antd";
import { DeleteOutlined, PlusOutlined, ReadOutlined, ThunderboltOutlined } from "@ant-design/icons";
import { showApiError } from "../api/client";
import { useSaveWorkspaceContext, useWorkspaceContextFull } from "../api/queries";
import type { Skill } from "../api/types";
import { useCan } from "../lib/can";
import { feedback } from "../lib/feedback";
import { ErrorState } from "./States";

const INSTRUCTIONS_TEMPLATE = `## 团队约定
- 所有输出使用简体中文，文件名也用中文
- 生成表格时第一行必须是标题行，数字保留两位小数
- 拿不准的地方先说明假设，不要自行编造数据

## 业务背景
- 我们的财年从 4 月开始
- 金额单位统一为人民币元`;

const SKILL_TEMPLATE = `## 适用场景
需要汇总一周的销售数据并输出周报时使用。

## 步骤
1. 读取 raw/ 目录下的每日销售表
2. 按区域汇总销售额、订单数、客单价
3. 与上周数据对比，算出环比
4. 输出 周报.md，包含概览、明细表、异常说明三部分

## 注意
- 缺失的日期在异常说明里列出，不要补零`;

interface Props {
  workspaceId: string | null;
  onClose: () => void;
}

/** 工作区说明与技能：对该工作区下所有会话生效，下一次运行开始采用。 */
export function WorkspaceContextModal({ workspaceId, onClose }: Props) {
  const query = useWorkspaceContextFull(workspaceId);
  const save = useSaveWorkspaceContext();
  const canUpdate = useCan()("workspaces", "update");
  const [instructions, setInstructions] = useState("");
  const [skills, setSkills] = useState<Skill[]>([]);
  const [dirty, setDirty] = useState(false);

  useEffect(() => {
    if (!query.data) return;
    setInstructions(query.data.workspace.instructions);
    setSkills(query.data.workspace.skills.map((skill) => ({ ...skill, content: skill.content ?? "" })));
    setDirty(false);
  }, [query.data]);

  const workspace = query.data?.workspace;
  const submit = async () => {
    if (!workspaceId) return;
    try {
      await save.mutateAsync({ workspaceId, body: { instructions, skills } });
      feedback.success("已保存，下一次运行开始生效");
      setDirty(false);
      onClose();
    } catch (error) {
      showApiError(error);
    }
  };

  return (
    <Modal
      open={!!workspaceId}
      title={
        <span>
          工作区说明与技能
          {workspace && <span className="text-tertiary" style={{ fontSize: 12, marginLeft: 8 }}>{workspace.name}</span>}
        </span>
      }
      width={760}
      onCancel={onClose}
      footer={[
        <Button key="cancel" onClick={onClose}>
          取消
        </Button>,
        <Button key="save" type="primary" loading={save.isPending} disabled={!canUpdate || !dirty} onClick={() => void submit()}>
          保存
        </Button>,
      ]}
      destroyOnHidden
    >
      {query.isLoading && <div className="skeleton" style={{ height: 320 }} />}
      {query.isError && <ErrorState title="无法加载工作区说明" error={query.error} onRetry={() => void query.refetch()} />}
      {!canUpdate && workspace && (
        <Alert type="info" showIcon style={{ marginBottom: 12 }} message="只有管理员可以修改工作区说明与技能，当前为只读预览" />
      )}
      {workspace && (
        <Tabs
          items={[
            {
              key: "instructions",
              label: (
                <span>
                  <ReadOutlined /> 工作区说明
                  {instructions && <Tag style={{ marginLeft: 6 }}>已配置</Tag>}
                </span>
              ),
              children: (
                <div className="anim-fade-in" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                  <div className="text-secondary" style={{ fontSize: 12 }}>
                    写给助手的长期约定：团队规范、业务背景、常用口径。该工作区下所有对话都会自动参考，相当于团队共享的说明文档。
                  </div>
                  <Input.TextArea
                    value={instructions}
                    onChange={(event) => {
                      setInstructions(event.target.value);
                      setDirty(true);
                    }}
                    disabled={!canUpdate}
                    rows={12}
                    maxLength={64_000}
                    showCount
                    placeholder={"例如：\n- 输出统一使用简体中文\n- 金额单位为人民币元，保留两位小数"}
                    style={{ fontFamily: "var(--font-mono)", fontSize: 12.5 }}
                  />
                  {canUpdate && (
                    <div>
                      <Button size="small" onClick={() => {
                        setInstructions((value) => (value.trim() ? `${value.trimEnd()}\n\n${INSTRUCTIONS_TEMPLATE}` : INSTRUCTIONS_TEMPLATE));
                        setDirty(true);
                      }}>
                        插入模板
                      </Button>
                    </div>
                  )}
                </div>
              ),
            },
            {
              key: "skills",
              label: (
                <span>
                  <ThunderboltOutlined /> 技能
                  <Tag style={{ marginLeft: 6 }}>{skills.length}</Tag>
                </span>
              ),
              children: (
                <div className="anim-fade-in" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                  <div className="text-secondary" style={{ fontSize: 12 }}>
                    把固定流程写成技能：助手遇到匹配的任务时会先读 SKILL.md，再按步骤执行。技能会以文件形式保存在工作区的 .agent/skills/ 下。
                  </div>
                  {skills.length === 0 && <div className="text-tertiary" style={{ padding: "12px 0", textAlign: "center" }}>还没有技能，点击下方按钮添加一个</div>}
                  {skills.map((skill, index) => (
                    <div key={skill.name} className="action-request">
                      <div className="action-request-head">
                        <Input
                          size="small"
                          placeholder="技能名（小写字母、数字、连字符）"
                          value={skill.name}
                          disabled={!canUpdate}
                          style={{ width: 220, fontFamily: "var(--font-mono)" }}
                          onChange={(event) => updateSkill(index, { name: event.target.value })}
                        />
                        <Input
                          size="small"
                          placeholder="一句话说明什么时候用这个技能"
                          value={skill.description}
                          disabled={!canUpdate}
                          style={{ flex: 1 }}
                          onChange={(event) => updateSkill(index, { description: event.target.value })}
                        />
                        {canUpdate && (
                          <Button type="text" size="small" danger icon={<DeleteOutlined />} onClick={() => removeSkill(index)} aria-label="删除技能" />
                        )}
                      </div>
                      <div className="action-request-body">
                        <Input.TextArea
                          value={skill.content}
                          disabled={!canUpdate}
                          onChange={(event) => updateSkill(index, { content: event.target.value })}
                          rows={8}
                          maxLength={64_000}
                          placeholder={SKILL_TEMPLATE}
                          style={{ fontFamily: "var(--font-mono)", fontSize: 12.5 }}
                        />
                      </div>
                    </div>
                  ))}
                  {canUpdate && (
                    <div>
                      <Button icon={<PlusOutlined />} onClick={addSkill}>
                        添加技能
                      </Button>
                    </div>
                  )}
                </div>
              ),
            },
          ]}
        />
      )}
    </Modal>
  );

  function updateSkill(index: number, patch: Partial<Skill>) {
    setSkills((previous) => previous.map((skill, i) => (i === index ? { ...skill, ...patch } : skill)));
    setDirty(true);
  }

  function addSkill() {
    setSkills((previous) => [...previous, { name: "", description: "", content: "" }]);
    setDirty(true);
  }

  function removeSkill(index: number) {
    setSkills((previous) => previous.filter((_, i) => i !== index));
    setDirty(true);
  }
}
