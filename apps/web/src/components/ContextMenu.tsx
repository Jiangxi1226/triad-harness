import { useCallback, useRef, useState, type MouseEvent as ReactMouseEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Dropdown } from "antd";

export interface MenuEntry {
  key: string;
  label: ReactNode;
  icon?: ReactNode;
  danger?: boolean;
  disabled?: boolean;
  shortcut?: string;
  onClick?: () => void;
}

export function divider(): { key: string } {
  return { key: "divider" };
}

interface ContextMenuState {
  x: number;
  y: number;
  entries: Array<MenuEntry | { key: string }>;
}

/** 右键菜单：在鼠标位置弹出，点击任意位置关闭。返回 open 与要挂载的 element（挂到 body，避免被侧栏的层叠上下文压住）。 */
export function useContextMenu() {
  const [state, setState] = useState<ContextMenuState | null>(null);
  const closer = useRef<(() => void) | null>(null);
  const open = useCallback((event: MouseEvent | ReactMouseEvent, entries: Array<MenuEntry | { key: string }>) => {
    event.preventDefault();
    event.stopPropagation();
    closer.current?.();
    setState({ x: event.clientX, y: event.clientY, entries });
  }, []);
  const close = useCallback(() => setState(null), []);
  closer.current = close;

  const items = state
    ? state.entries.map((entry) =>
        "label" in entry
          ? {
              key: entry.key,
              label: (
                <span className="ctx-item">
                  <span className="ctx-icon">{entry.icon}</span>
                  <span className="ctx-label">{entry.label}</span>
                  {entry.shortcut && <span className="ctx-shortcut">{entry.shortcut}</span>}
                </span>
              ),
              danger: entry.danger,
              disabled: entry.disabled,
              onClick: () => {
                close();
                entry.onClick?.();
              },
            }
          : { type: "divider" as const },
      )
    : [];

  const element = state
    ? createPortal(
        <>
          <div
            className="ctx-backdrop"
            onMouseDown={close}
            onContextMenu={(event) => {
              event.preventDefault();
              close();
            }}
          />
          <Dropdown
            open
            trigger={[]}
            menu={{ items }}
            onOpenChange={(next) => {
              if (!next) close();
            }}
            overlayClassName="ctx-menu"
          >
            <div style={{ position: "fixed", left: state.x, top: state.y, width: 1, height: 1, zIndex: 1060 }} />
          </Dropdown>
        </>,
        document.body,
      )
    : null;

  return { open, close, element };
}
