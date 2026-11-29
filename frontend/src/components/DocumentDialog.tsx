import { useEffect, useRef, useState } from "react";
import { FileText, X } from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { getDocumentText } from "../lib/api";

interface DocumentDialogProps {
  documentId: string;
  section: string | null;
  onClose: () => void;
}

export function DocumentDialog({ documentId, section, onClose }: DocumentDialogProps) {
  const [content, setContent] = useState("");
  const [error, setError] = useState("");
  const bodyRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    setContent("");
    setError("");
    getDocumentText(documentId, controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return;
        if (data.error) setError("文档不存在");
        else setContent(data.content);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : "文档加载失败");
      });
    return () => controller.abort();
  }, [documentId]);

  useEffect(() => {
    if (!content || !section) return;
    const target = bodyRef.current?.querySelector("h2, h3");
    const nodes = Array.from(bodyRef.current?.querySelectorAll("h2, h3") ?? []);
    const match = nodes.find((node) => node.textContent?.includes(section.replace(/^\d+\.\s*/, "")));
    if (match) {
      match.scrollIntoView({ block: "start" });
      match.classList.add("doc-highlight");
    } else if (target) {
      target.scrollIntoView({ block: "start" });
    }
  }, [content, section]);

  return <aside className="doc-dialog" aria-label="知识库文档">
      <div className="doc-dialog-head">
        <FileText size={18} />
        <span className="doc-dialog-title">{documentId}</span>
        {section && <span className="doc-dialog-section">{section}</span>}
        <button className="icon-button" onClick={onClose} aria-label="关闭文档"><X size={18} /></button>
      </div>
      <div className="doc-dialog-body" ref={bodyRef}>
        {error ? <p className="doc-error">{error}</p>
          : content ? <div className="markdown"><ReactMarkdown remarkPlugins={[remarkGfm]}>{content}</ReactMarkdown></div>
            : <p className="doc-loading">加载中…</p>}
      </div>
  </aside>;
}
