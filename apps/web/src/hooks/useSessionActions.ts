import { App } from "antd";
import { useBatchSessions, useDeleteSession, usePatchSession } from "../api/queries";
import type { BatchSessionsResponse, Session } from "../api/types";
import { showApiError } from "../api/client";
import { copyText } from "../lib/clipboard";
import { feedback } from "../lib/feedback";
import { truncate } from "../lib/format";
import { useUiStore } from "../stores/ui";

function report(result: BatchSessionsResponse, verb: string) {
  // 只统计真正的会话结果项，忽略可能夹带的元数据字段（如旧后端的 _objects_removed）
  const rows = Object.values(result.results).filter(
    (row): row is BatchSessionsResponse["results"][string] => typeof row === "object" && row !== null && typeof row.ok === "boolean",
  );
  const failed = rows.filter((row) => !row.ok).length;
  const done = rows.length - failed;
  const cancelled = rows.reduce((sum, row) => sum + (row.cancelled_runs || 0), 0);
  if (failed === 0) {
    feedback.success(`已${verb} ${done} 个会话${cancelled ? `，并中断 ${cancelled} 个进行中的运行` : ""}`);
  } else {
    const reason = rows.find((row) => !row.ok)?.error;
    feedback.error(`已${verb} ${done} 个，${failed} 个未成功${reason ? `（${reason}）` : ""}`);
  }
}

/** 会话整理动作：重命名、置顶、归档、删除、批量操作。集中处理提示、错误与标签页同步。 */
export function useSessionActions() {
  const patch = usePatchSession();
  const remove = useDeleteSession();
  const batch = useBatchSessions();
  const drop = useUiStore((state) => state.dropClosedSessions);
  const renameTab = useUiStore((state) => state.renameTab);
  const { modal } = App.useApp();

  const run = async (task: () => Promise<unknown>, okMessage: string) => {
    try {
      await task();
      if (okMessage) feedback.success(okMessage);
    } catch (error) {
      showApiError(error);
    }
  };

  const confirmRemove = (sessions: Session[]) => {
    const label = sessions.length === 1 ? `删除会话「${truncate(sessions[0].title, 30)}」？` : `删除选中的 ${sessions.length} 个会话？`;
    modal.confirm({
      title: label,
      content: "进行中的运行会被立即中断。会话下的运行记录、生成的文件和快照会一并删除，无法恢复。用量与审计记录按合规要求保留。",
      okText: "删除",
      okButtonProps: { danger: true },
      cancelText: "取消",
      onOk: () =>
        run(async () => {
          if (sessions.length === 1) {
            const result = await remove.mutateAsync(sessions[0].id);
            drop([sessions[0].id]);
            feedback.success(result.cancelled_runs
              ? `已删除会话，并中断 ${result.cancelled_runs} 个进行中的运行`
              : "已删除会话");
          } else {
            report(await batch.mutateAsync({ action: "delete", ids: sessions.map((s) => s.id) }), "删除");
            drop(sessions.map((s) => s.id));
          }
        }, ""),
    });
  };

  return {
    rename: (session: Session, title: string) =>
      run(async () => {
        await patch.mutateAsync({ sessionId: session.id, body: { title } });
        renameTab(session.id, title);
      }, "已重命名"),
    togglePin: (session: Session) =>
      run(() => patch.mutateAsync({ sessionId: session.id, body: { pinned: !session.pinned_at } }), session.pinned_at ? "已取消置顶" : "已置顶"),
    toggleArchive: (session: Session) =>
      run(async () => {
        await patch.mutateAsync({ sessionId: session.id, body: { archived: !session.archived_at } });
        if (!session.archived_at) drop([session.id]);
      }, session.archived_at ? "已恢复到会话列表" : "已归档"),
    remove: (session: Session) => confirmRemove([session]),
    bulkArchive: (sessions: Session[]) =>
      run(async () => {
        const result = await batch.mutateAsync({ action: "archive", ids: sessions.map((s) => s.id) });
        report(result, "归档");
        drop(sessions.map((s) => s.id));
      }, "已归档"),
    bulkUnarchive: (sessions: Session[]) =>
      run(async () => {
        report(await batch.mutateAsync({ action: "unarchive", ids: sessions.map((s) => s.id) }), "恢复");
      }, "已恢复"),
    bulkRemove: (sessions: Session[]) => confirmRemove(sessions),
    copyId: (session: Session) => {
      void copyText(session.id).then((ok) => (ok ? feedback.success("已复制会话 ID") : feedback.error("复制失败，请手动复制")));
    },
  };
}

export type SessionActions = ReturnType<typeof useSessionActions>;
