import { useEffect, useState } from "react";
import { Activity, Check, ChevronDown, Copy, ExternalLink, X } from "lucide-react";
import { getTrace, type TracePayloadGroup, type TraceReplay } from "../lib/api";

interface TraceDialogProps {
  traceId: string;
  query: string;
  onClose: () => void;
  onOpenReport?: () => void;
}

function PayloadGroup({ group }: { group: TracePayloadGroup }) {
  return <div className="trace-group">
    <div className="trace-group-title">{group.title}</div>
    {group.type === "text" && <div className="trace-group-text">{group.text || "-"}</div>}
    {group.type === "list" && <ul className="trace-group-list">{(group.items ?? []).map((item, i) => <li key={i}>{item}</li>)}</ul>}
    {group.type === "table" && <div className="trace-table-wrap"><table className="trace-table">
      <thead><tr>{(group.columns ?? []).map((col, i) => <th key={i}>{col}</th>)}</tr></thead>
      <tbody>{(group.rows ?? []).map((row, i) => <tr key={i}>{row.map((cell, j) => <td key={j} title={cell}>{cell || "-"}</td>)}</tr>)}</tbody>
    </table></div>}
  </div>;
}

export function TraceDialog({ traceId, query, onClose, onOpenReport }: TraceDialogProps) {
  const [data, setData] = useState<TraceReplay | null>(null);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);
  const [expanded, setExpanded] = useState<Set<number>>(new Set());

  useEffect(() => {
    const controller = new AbortController();
    setData(null);
    setExpanded(new Set());
    setError("");
    getTrace(traceId, controller.signal)
      .then(setData)
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : "Trace 加载失败");
      });
    return () => controller.abort();
  }, [traceId]);

  function toggle(index: number) {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(index)) next.delete(index);
      else next.add(index);
      return next;
    });
  }

  async function copyId() {
    try {
      await navigator.clipboard.writeText(traceId);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch { /* 剪贴板不可用时忽略 */ }
  }

  const summary = data?.summary;

  return <aside className="doc-dialog trace-dialog" aria-label="执行过程">
    <div className="doc-dialog-head">
      <Activity size={17} />
      <span className="doc-dialog-title">执行过程</span>
      <span className="trace-id-chip" title={traceId}>{traceId}</span>
      {onOpenReport && <button className="icon-button" onClick={onOpenReport} aria-label="新标签展开完整报告" title="新标签展开完整报告（含向量分布图）"><ExternalLink size={15} /></button>}
      <button className="icon-button" onClick={() => void copyId()} aria-label="复制 trace_id" title={copied ? "已复制" : "复制 trace_id"}>{copied ? <Check size={15} /> : <Copy size={15} />}</button>
      <button className="icon-button" onClick={onClose} aria-label="关闭执行过程" title="关闭"><X size={17} /></button>
    </div>
    <div className="doc-dialog-body trace-dialog-body">
      {error ? <p className="doc-error">{error}</p>
        : !data ? <p className="doc-loading">加载中…</p>
          : <>
            <div className="trace-query"><b>用户问题</b><span>{summary?.query && summary.query !== "-" ? summary.query : (query || "-")}</span></div>
            <div className="trace-summary">
              <span>策略 <b>{summary?.strategy || "-"}</b></span>
              <span>意图 <b>{summary?.intent || "-"}</b></span>
              <span>总耗时 <b>{summary?.latency_ms || "-"} ms</b></span>
              <span>LLM 调用 <b>{summary?.llm_calls || "-"}</b></span>
              <span>tokens <b>{summary?.tokens || "-"}</b></span>
            </div>
            <div className="trace-steps">
              {(data.steps ?? []).map((step, index) => {
                const groups = step.payload?.groups ?? [];
                const isOpen = expanded.has(index);
                return <div className={`trace-step kind-${step.kind || ""} ${groups.length ? "trace-step-expandable" : ""}`} key={`${step.time}-${index}`}>
                  <button className="trace-step-main" onClick={() => groups.length && toggle(index)} disabled={!groups.length} aria-expanded={isOpen}>
                    <span className="trace-time">{step.time}</span>
                    <span className="trace-stage">{index + 1}. {step.stage}</span>
                    <span className="trace-detail">{step.detail}</span>
                    <span className="trace-chevron">{groups.length ? <ChevronDown size={14} className={isOpen ? "rotated" : ""} /> : null}</span>
                    <span className="trace-duration">{step.duration || ""}</span>
                  </button>
                  {isOpen && groups.length > 0 && <div className="trace-step-detail">{groups.map((group, gi) => <PayloadGroup group={group} key={gi} />)}</div>}
                </div>;
              })}
              {!data.steps?.length && <p className="doc-loading">暂无匹配的 Trace 日志事件</p>}
            </div>
          </>}
    </div>
  </aside>;
}
