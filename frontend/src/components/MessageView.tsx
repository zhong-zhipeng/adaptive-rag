import { useEffect, useRef, useState } from "react";
import { Activity, Check, Copy, RotateCcw, ShieldCheck } from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { ActionProposal, Citation, Conversation, Message } from "../types";
import { Logo } from "./Logo";

function CitationList({ citations, onOpen }: { citations: Citation[]; onOpen: (documentId: string, section: string | null) => void }) {
  const unique = citations.filter((item, index, all) => all.findIndex((other) => other.chunk_id === item.chunk_id) === index);
  if (!unique.length) return null;
  return <div className="citation-list" aria-label="回答来源">
    <span className="citation-heading">来源</span>
    {unique.map((item, index) => <button type="button" className="citation" key={item.chunk_id} title={`打开文档：${item.document_id}`} onClick={() => onOpen(item.document_id, item.section)}>
      <span className="citation-index">{index + 1}</span><span>{item.title}{item.section ? ` · ${item.section}` : ""}</span>
    </button>)}
  </div>;
}

function ActionCard({ action, onConfirm, onCancel, disabled }: { action: ActionProposal; onConfirm: () => void; onCancel: () => void; disabled: boolean }) {
  const entries = Object.entries(action.arguments ?? {});
  return <div className="action-card">
    <div className="action-icon"><ShieldCheck size={18} strokeWidth={1.7} /></div>
    <div className="action-content">
      <div className="action-head"><strong>需要确认操作</strong><span className="action-badge">{action.tool_name}</span></div>
      <p>{action.summary}</p>
      {entries.length > 0 && <dl className="action-args">{entries.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{typeof v === "string" ? v : JSON.stringify(v)}</dd></div>)}</dl>}
      <div className="action-buttons"><button className="confirm-button" disabled={disabled} onClick={onConfirm}>确认执行</button><button className="cancel-button" disabled={disabled} onClick={onCancel}>取消</button></div>
    </div>
  </div>;
}

interface MessageViewProps {
  conversation: Conversation;
  busy: boolean;
  onConfirm: (action: ActionProposal, messageId: string) => void;
  onCancel: (messageId: string) => void;
  onRetry?: (prompt: string) => void;
  onOpenDocument?: (documentId: string, section: string | null) => void;
  onOpenTrace?: (traceId: string, query: string, answer: string) => void;
}

export function MessageView({ conversation, busy, onConfirm, onCancel, onRetry, onOpenDocument, onOpenTrace }: MessageViewProps) {
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement>(null);
  useEffect(() => { endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" }); }, [conversation.messages]);

  async function copy(message: Message) {
    try {
      await navigator.clipboard.writeText(message.content);
      setCopiedId(message.id);
      window.setTimeout(() => setCopiedId(null), 1800);
    } catch { /* Clipboard can be unavailable on insecure origins. */ }
  }

  return <div className="message-list" aria-label="对话内容">
    {conversation.messages.map((message, index) => message.role === "user"
      ? <div className="message user-message" key={message.id}><div className="user-bubble">{message.content}</div></div>
      : <div className="message assistant-message" key={message.id}>
          <div className="assistant-avatar"><Logo small /></div>
          <div className="assistant-body">
            {message.content ? <div className={`markdown ${message.state === "error" ? "message-error" : ""}`}><ReactMarkdown remarkPlugins={[remarkGfm]}>{message.content}</ReactMarkdown></div> : <div className="thinking"><span /><span /><span /></div>}
            {message.state === "complete" && <>
              <CitationList citations={message.citations ?? []} onOpen={(documentId, section) => onOpenDocument?.(documentId, section)} />
              {message.pendingAction && <ActionCard action={message.pendingAction} disabled={busy} onConfirm={() => onConfirm(message.pendingAction!, message.id)} onCancel={() => onCancel(message.id)} />}
              <div className="message-tools">
                {message.traceId && <button className="report-chip" aria-label="查看执行过程" title="查看本次回答的检索与执行过程" onClick={() => { const previous = conversation.messages[index - 1]; onOpenTrace?.(message.traceId!, previous?.role === "user" ? previous.content : "", message.content); }}><Activity size={13} /> 执行过程</button>}
                <button aria-label="复制回答" title="复制回答" onClick={() => void copy(message)}>{copiedId === message.id ? <Check size={16} /> : <Copy size={16} />}</button>
              </div>
            </>}
            {(message.state === "error" || message.state === "stopped") && <div className="message-tools">
              <span className="message-note">{message.state === "stopped" ? "生成已停止" : "生成失败"}</span>
              {!busy && conversation.messages[index - 1]?.role === "user" && <button className="trace-chip" aria-label="重试" onClick={() => { const prev = conversation.messages[index - 1]; if (prev) onRetry?.(prev.content); }}><RotateCcw size={12} /> 重试</button>}
            </div>}
          </div>
        </div>)}
    <div ref={endRef} />
  </div>;
}
