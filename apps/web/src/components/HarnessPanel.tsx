import { useState } from "react";
import { Alert, Button, Checkbox, Empty, Input, Popconfirm, Space, Table, Tag } from "antd";
import type { ColumnsType } from "antd/es/table";
import { CopyOutlined, ReloadOutlined, SaveOutlined, UndoOutlined } from "@ant-design/icons";
import { showApiError } from "../api/client";
import {
  useCreateHarnessCheckpoint,
  useHarnessCheckpoints,
  useHarnessDiff,
  useHarnessStatus,
  useRestoreHarnessCheckpoint,
} from "../api/queries";
import type { HarnessCheckpoint } from "../api/types";
import { isTerminalStatus } from "../api/types";
import { useCan } from "../lib/can";
import { copyText } from "../lib/clipboard";
import { feedback } from "../lib/feedback";
import { formatDateTime } from "../lib/format";

export function HarnessPanel({ runId, runStatus }: { runId: string; runStatus: string | null }) {
  const can = useCan();
  const status = useHarnessStatus(runId);
  const diff = useHarnessDiff(runId);
  const checkpoints = useHarnessCheckpoints(runId);
  const create = useCreateHarnessCheckpoint(runId);
  const restore = useRestoreHarnessCheckpoint(runId);
  const [message, setMessage] = useState("");
  const [clean, setClean] = useState(false);
  const writable = can("harness", "write") && isTerminalStatus(runStatus);

  const refresh = () => {
    void status.refetch();
    void diff.refetch();
    void checkpoints.refetch();
  };

  const copyDiff = () => {
    const patch = diff.data?.patch ?? "";
    if (!patch) return;
    void copyText(patch).then((ok) => (ok ? feedback.success("已复制 diff") : feedback.error("复制失败")));
  };

  const columns: ColumnsType<HarnessCheckpoint> = [
    {
      title: "检查点",
      dataIndex: "short",
      width: 110,
      render: (value: string) => <span className="mono">{value}</span>,
    },
    { title: "说明", dataIndex: "message", ellipsis: true },
    {
      title: "时间",
      dataIndex: "timestamp",
      width: 170,
      render: (value: string | null) => (value ? formatDateTime(value) : "-"),
    },
    {
      title: "操作",
      key: "action",
      width: 100,
      render: (_: unknown, record: HarnessCheckpoint) => (
        <Popconfirm
          title={`恢复到 ${record.short}？`}
          description={clean ? "当前改动会先自动保存；未跟踪文件会被删除。" : "当前改动会先自动保存。"}
          disabled={!writable}
          onConfirm={() =>
            restore.mutate(
              { commit: record.commit, clean, save_current: true },
              {
                onSuccess: () => feedback.success(`已恢复到 ${record.short}`),
                onError: showApiError,
              },
            )
          }
        >
          <Button size="small" icon={<UndoOutlined />} disabled={!writable} loading={restore.isPending}>
            恢复
          </Button>
        </Popconfirm>
      ),
    },
  ];

  const active = runStatus ? !isTerminalStatus(runStatus) : false;

  return (
    <div className="page-stack">
      {active && (
        <Alert
          type="info"
          showIcon
          message="运行进行中：diff 可查看，创建检查点和恢复需要等运行结束。"
          style={{ marginBottom: 8 }}
        />
      )}
      <div className="panel">
        <div className="panel-body">
          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <strong>工作区状态</strong>
            {status.data && (
              <>
                <Tag>{status.data.branch ?? "无分支"}</Tag>
                <Tag color={status.data.dirty ? "orange" : "green"}>{status.data.dirty ? "有未保存改动" : "工作区干净"}</Tag>
                <Tag>检查点 {status.data.checkpoint_count}</Tag>
                <span className="text-secondary mono">HEAD {status.data.head ?? "-"}</span>
              </>
            )}
            <span style={{ flex: 1 }} />
            <Button size="small" icon={<ReloadOutlined />} onClick={refresh} loading={status.isFetching || diff.isFetching}>
              刷新
            </Button>
          </div>
          {status.isError && (
            <Alert
              type="warning"
              showIcon
              style={{ marginTop: 8 }}
              message="无法读取工作区"
              description={status.error instanceof Error ? status.error.message : "工作区可能已被清理"}
            />
          )}
          {status.data && Object.keys(status.data.counts).length > 0 && (
            <div className="text-secondary" style={{ marginTop: 6, fontSize: 12 }}>
              {Object.entries(status.data.counts)
                .filter(([, value]) => value > 0)
                .map(([key, value]) => `${key} ${value}`)
                .join(" · ") || "没有变更"}
            </div>
          )}
          {status.data && status.data.changes.length > 0 && (
            <div style={{ marginTop: 8, maxHeight: 180, overflow: "auto" }} className="mono">
              {status.data.changes.map((change) => (
                <div key={`${change.status}-${change.path}`} style={{ fontSize: 12 }}>
                  <span className="text-secondary">{change.status}</span> {change.path}
                  {change.from ? <span className="text-tertiary"> ← {change.from}</span> : null}
                </div>
              ))}
            </div>
          )}
          <Space.Compact style={{ width: "100%", marginTop: 10 }}>
            <Input
              placeholder="检查点说明，例如：完成登录接口"
              value={message}
              maxLength={200}
              onChange={(event) => setMessage(event.target.value)}
              disabled={!writable}
            />
            <Button
              type="primary"
              icon={<SaveOutlined />}
              disabled={!writable}
              loading={create.isPending}
              onClick={() =>
                create.mutate(message, {
                  onSuccess: (data) => {
                    feedback.success(`已保存检查点 ${data.short}`);
                    setMessage("");
                  },
                  onError: showApiError,
                })
              }
            >
              保存检查点
            </Button>
          </Space.Compact>
          {!writable && can("harness", "read") && (
            <div className="text-tertiary" style={{ marginTop: 4, fontSize: 12 }}>
              当前角色只读，或运行尚未结束，不能修改检查点。
            </div>
          )}
        </div>
      </div>

      <div className="panel">
        <div className="panel-body">
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <strong>工作区 diff</strong>
            <span className="text-secondary" style={{ fontSize: 12 }}>
              {diff.data?.head ? `相对检查点 ${diff.data.head}` : "还没有检查点，显示全部未跟踪内容"}
            </span>
            <span style={{ flex: 1 }} />
            <Button size="small" icon={<CopyOutlined />} onClick={copyDiff} disabled={!diff.data?.patch}>
              复制
            </Button>
          </div>
          {diff.isError ? (
            <Alert type="warning" showIcon style={{ marginTop: 8 }} message="无法读取 diff" description={diff.error instanceof Error ? diff.error.message : "工作区可能已被清理"} />
          ) : diff.data?.patch ? (
            <pre className="mono" style={{ marginTop: 8, maxHeight: 420, overflow: "auto", whiteSpace: "pre-wrap", fontSize: 12 }}>
              {diff.data.patch}
            </pre>
          ) : (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="没有未保存的改动" style={{ margin: "16px 0" }} />
          )}
        </div>
      </div>

      <div className="panel">
        <div className="panel-body">
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8 }}>
            <strong>检查点</strong>
            <span className="text-secondary" style={{ fontSize: 12 }}>
              恢复前会自动保存当前改动
            </span>
            <span style={{ flex: 1 }} />
            <Checkbox checked={clean} onChange={(event) => setClean(event.target.checked)}>
              恢复时删除未跟踪文件
            </Checkbox>
          </div>
          <Table
            size="small"
            rowKey="commit"
            loading={checkpoints.isLoading}
            columns={columns}
            dataSource={checkpoints.data?.checkpoints ?? []}
            pagination={{ pageSize: 8, hideOnSinglePage: true }}
            locale={{ emptyText: "还没有检查点" }}
          />
        </div>
      </div>

    </div>
  );
}
