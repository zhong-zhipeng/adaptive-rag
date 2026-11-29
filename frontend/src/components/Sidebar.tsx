import { useState } from "react";
import { BookOpen, Check, Moon, PanelLeftClose, Plus, Search, Settings, Sun, Trash2, X } from "lucide-react";
import type { Conversation } from "../types";
import { Logo } from "./Logo";

function dateGroup(timestamp: number): string {
  const today = new Date();
  const date = new Date(timestamp);
  if (date.toDateString() === today.toDateString()) return "今天";
  const yesterday = new Date(today);
  yesterday.setDate(today.getDate() - 1);
  if (date.toDateString() === yesterday.toDateString()) return "昨天";
  if (today.getTime() - timestamp < 7 * 24 * 60 * 60 * 1000) return "过去 7 天";
  return "更早";
}

interface SidebarProps {
  conversations: Conversation[];
  activeId: string | null;
  open: boolean;
  onClose: () => void;
  onNew: () => void;
  onSelect: (id: string) => void;
  onRemove: (id: string) => void;
  onSearch: () => void;
  onTheme: () => void;
  onOpenPanel: () => void;
  onOpenSettings: () => void;
  theme: "light" | "dark";
}

export function Sidebar(props: SidebarProps) {
  const [confirmId, setConfirmId] = useState<string | null>(null);
  const groups = new Map<string, Conversation[]>();
  for (const item of [...props.conversations].sort((a, b) => b.updatedAt - a.updatedAt)) {
    const key = dateGroup(item.updatedAt);
    groups.set(key, [...(groups.get(key) ?? []), item]);
  }

  return <>
    {props.open && <button className="sidebar-scrim" aria-label="关闭侧栏" onClick={props.onClose} />}
    <aside className={`sidebar ${props.open ? "sidebar-open" : ""}`} aria-label="对话侧栏">
      <div className="sidebar-top">
        <div className="sidebar-brand"><Logo small /><span>Adaptive RAG</span></div>
        <button className="icon-button sidebar-toggle" aria-label="收起侧栏" title="收起侧栏" onClick={props.onClose}><PanelLeftClose size={17} strokeWidth={1.6} /></button>
      </div>
      <div className="sidebar-actions">
        <button className="sidebar-action primary-action" onClick={props.onNew}><Plus size={16} strokeWidth={1.8} /><span>新建对话</span></button>
        <button className="sidebar-action" onClick={props.onSearch}><Search size={15} strokeWidth={1.6} /><span>搜索对话</span><kbd>⌘K</kbd></button>
      </div>
      <nav className="conversation-list" aria-label="本地对话列表">
        {[...groups].map(([group, conversations]) => <div className="conversation-group" key={group}>
          <h2>{group}</h2>
          {conversations.map((item) => {
            const confirming = confirmId === item.id;
            return <div className={`conversation-row ${props.activeId === item.id ? "selected" : ""} ${confirming ? "confirming" : ""}`} key={item.id}>
              <button className="conversation-select" onClick={() => { setConfirmId(null); props.onSelect(item.id); }} title={item.title}>
                <span>{item.title}</span>
              </button>
              {confirming ? <div className="conversation-confirm">
                <button className="confirm-del" title="确认删除" aria-label="确认删除" onClick={() => { setConfirmId(null); props.onRemove(item.id); }}><Check size={14} /></button>
                <button className="cancel-del" title="取消删除" aria-label="取消删除" onClick={() => setConfirmId(null)}><X size={14} /></button>
              </div> : <button className="conversation-delete" title="删除对话" aria-label={`删除对话 ${item.title}`} onClick={() => setConfirmId(item.id)}><Trash2 size={14} strokeWidth={1.6} /></button>}
            </div>;
          })}
        </div>)}
      </nav>
      <div className="sidebar-footer">
        <button className="sidebar-footer-button" onClick={props.onTheme}>
          {props.theme === "light" ? <Moon size={16} strokeWidth={1.6} /> : <Sun size={16} strokeWidth={1.6} />}
          <span>{props.theme === "light" ? "深色模式" : "浅色模式"}</span>
        </button>
        <button className="sidebar-footer-button" onClick={props.onOpenPanel} title="浏览知识库文档">
          <BookOpen size={16} strokeWidth={1.6} />
          <span>知识库</span>
        </button>
        <button className="sidebar-footer-button" onClick={props.onOpenSettings} title="查看或更换 API 配置">
          <Settings size={16} strokeWidth={1.6} />
          <span>模型设置</span>
        </button>
      </div>
    </aside>
  </>;
}
