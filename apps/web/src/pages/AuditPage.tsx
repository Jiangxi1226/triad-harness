import { useEffect, useMemo, useState, type MouseEvent as ReactMouseEvent } from "react";
import { Button, Descriptions, Drawer, Empty, Input, Table } from "antd";
import type { ColumnsType } from "antd/es/table";
import { SearchOutlined } from "@ant-design/icons";
import { useAudit } from "../api/queries";
import type { AuditEntry } from "../api/types";
import { divider, useContextMenu } from "../components/ContextMenu";
import { JsonEditor } from "../components/JsonEditor";
import { ErrorState, PageHeader } from "../components/States";
import { Chip, type Tone } from "../components/Tone";
import { useCan } from "../lib/can";
import { copyText } from "../lib/clipboard";
import { toPrettyJson } from "../lib/code";
import { formatDateTime, shortHash } from "../lib/format";
import { feedback } from "../lib/feedback";
import { ACTOR_LABEL, actionLabel } from "../lib/labels";

const TABLE_PAGE = 50;
const ACTOR_TONE: Record<string, Tone> = { user: "accent", worker: "neutral", system: "purple" };

export function AuditPage() {
  const can = useCan();
  if (!can("audit", "read")) return <div className="page-body"><ErrorState title="没有查看操作日志的权限" error={new Error("当前角色看不到审计记录")} /></div>;
  return <Audit />;
}

function Audit() {
  const audit = useAudit(true);
  const [selected, setSelected] = useState<AuditEntry | null>(null);
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState("");
  const contextMenu = useContextMenu();
  const entries = useMemo(() => audit.data?.pages.flatMap((item) => item.entries) ?? [], [audit.data]);
  const keyword = search.trim().toLowerCase();
  const filtered = useMemo(
    () => (keyword ? entries.filter((entry) => `${entry.action} ${entry.resource_type} ${entry.resource_id ?? ""} ${entry.actor_id ?? ""} ${entry.ip ?? ""} ${actionLabel(entry.action)}`.toLowerCase().includes(keyword)) : entries),
    [entries, keyword],
  );
  const pageCount = audit.data?.pages.length ?? 0;

  useEffect(() => {
    if (pageCount > 1) setPage(Math.ceil(entries.length / TABLE_PAGE));
  }, [pageCount, entries.length]);

  const onRowMenu = (event: ReactMouseEvent, entry: AuditEntry) => {
    contextMenu.open(event, [
      { key: "detail", label: "查看详情", onClick: () => setSelected(entry) },
      { key: "copy-json", label: "复制记录 JSON", onClick: () => void copyText(toPrettyJson(entry)).then((ok) => (ok ? feedback.success("已复制") : feedback.error("复制失败"))) },
      ...(entry.resource_id
        ? [{ key: "copy-resource", label: "复制资源 ID", onClick: () => void copyText(entry.resource_id ?? "").then((ok) => (ok ? feedback.success("已复制") : feedback.error("复制失败"))) }]
        : []),
      divider(),
      { key: "filter", label: `只看「${actionLabel(entry.action)}」`, onClick: () => setSearch(entry.action) },
    ]);
  };

  const columns: ColumnsType<AuditEntry> = [
    { title: "ID", dataIndex: "id", width: 80 },
    { title: "时间", dataIndex: "ts", width: 160, render: formatDateTime },
    {
      title: "操作者",
      width: 200,
      render: (_value: unknown, record) => (
        <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
          <Chip tone={ACTOR_TONE[record.actor_type ?? ""] ?? "neutral"}>{ACTOR_LABEL[record.actor_type ?? ""] ?? record.actor_type ?? "-"}</Chip>
          <span className="mono truncate" style={{ maxWidth: 130, color: "var(--text-2)" }} title={record.actor_id ?? ""}>
            {record.actor_id ? shortHash(record.actor_id, 8) : "-"}
          </span>
        </span>
      ),
    },
    {
      title: "动作",
      dataIndex: "action",
      width: 240,
      render: (action: string) => (
        <span>
          <div>{actionLabel(action)}</div>
          <div className="mono" style={{ color: "var(--text-3)", fontSize: 11 }}>
            {action}
          </div>
        </span>
      ),
    },
    {
      title: "资源",
      width: 220,
      render: (_value: unknown, record) => (
        <span className="truncate" style={{ display: "block", maxWidth: 220 }} title={record.resource_id ?? ""}>
          {record.resource_type}
          {record.resource_id ? <span className="mono" style={{ color: "var(--text-3)", marginLeft: 6 }}>{shortHash(record.resource_id, 8)}</span> : null}
        </span>
      ),
    },
    { title: "来源 IP", dataIndex: "ip", width: 130, render: (value: string | null) => value || "-" },
  ];

  return (
    <div className="page-body">
      <PageHeader
        title="操作日志"
        description="谁在什么时候做了什么。记录只追加、不清理。"
        extra={<Input allowClear prefix={<SearchOutlined />} placeholder="按动作、资源、操作者筛选" value={search} onChange={(event) => { setSearch(event.target.value); setPage(1); }} style={{ width: 260 }} />}
      />
      {audit.isError && <ErrorState title="无法加载操作日志" error={audit.error} onRetry={() => void audit.refetch()} />}
      <div className="row-list" style={{ background: "var(--bg-3)" }}>
        <Table
          rowKey="id"
          size="small"
          loading={audit.isLoading}
          dataSource={filtered}
          columns={columns}
          scroll={{ x: 1100 }}
          pagination={{ current: page, pageSize: TABLE_PAGE, showSizeChanger: false, onChange: setPage, showTotal: (total) => `已加载 ${total} 条` }}
          locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={keyword ? "没有匹配的记录" : "暂无操作记录"} /> }}
          onRow={(record) => ({
            onClick: () => setSelected(record),
            onContextMenu: (event) => onRowMenu(event, record),
            style: { cursor: "pointer" },
          })}
          footer={() =>
            audit.hasNextPage ? (
              <div style={{ textAlign: "center", padding: 8 }}>
                <Button type="link" loading={audit.isFetchingNextPage} onClick={() => void audit.fetchNextPage()}>
                  加载更早的记录
                </Button>
              </div>
            ) : (
              <span />
            )
          }
        />
      </div>
      <Drawer title={`操作记录 #${selected?.id ?? ""}`} width={760} open={selected !== null} onClose={() => setSelected(null)} destroyOnHidden>
        {selected && (
          <div className="anim-fade-in" style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            <Descriptions
              size="small"
              bordered
              column={2}
              items={[
                { key: "id", label: "ID", children: selected.id },
                { key: "ts", label: "时间", children: formatDateTime(selected.ts) },
                { key: "actor_type", label: "操作者类型", children: ACTOR_LABEL[selected.actor_type ?? ""] ?? selected.actor_type ?? "-" },
                { key: "actor_id", label: "操作者", children: selected.actor_id ?? "-" },
                { key: "action", label: "动作", children: `${actionLabel(selected.action)}（${selected.action}）` },
                { key: "resource", label: "资源", children: `${selected.resource_type} / ${selected.resource_id ?? "-"}` },
                { key: "ip", label: "来源 IP", children: selected.ip ?? "-", span: 2 },
              ]}
            />
            <div>
              <div className="section-title" style={{ marginTop: 0 }}>
                详细内容
              </div>
              <JsonEditor value={toPrettyJson(selected.detail)} language="json" height={360} />
            </div>
          </div>
        )}
      </Drawer>
      {contextMenu.element}
    </div>
  );
}
