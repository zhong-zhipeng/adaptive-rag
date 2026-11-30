import { useEffect, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, Ban, Package, Maximize2, Minimize2, Moon, PanelLeftOpen, RotateCcw, ShieldCheck, Sun } from "lucide-react";
import { checkHealth, getCapabilities, getLLMConfig, type LLMConfig } from "./lib/api";
import { useChat } from "./hooks/useChat";
import { Composer } from "./components/Composer";
import { DocumentDialog } from "./components/DocumentDialog";
import { Logo } from "./components/Logo";
import { MessageView } from "./components/MessageView";
import { SearchDialog } from "./components/SearchDialog";
import { SettingsDialog } from "./components/SettingsDialog";
import { Sidebar } from "./components/Sidebar";
import { TraceDialog } from "./components/TraceDialog";
import type { ActionProposal, Capabilities } from "./types";

type RightPanel = { type: "doc"; documentId: string; section: string | null } | { type: "trace"; traceId: string; query: string; answer: string } | null;

const SUGGESTIONS = [
  { Icon: RotateCcw, title: "政策检索", prompt: "定制商品过了七天，但有质量问题还能退吗？" },
  { Icon: Package, title: "物流查询", prompt: "帮我查一下 ORD10002 的物流进度" },
  { Icon: ShieldCheck, title: "取消订单", prompt: "帮我取消订单 ORD10001" },
  { Icon: Ban, title: "无答案拒答", prompt: "你们平台支持用比特币支付吗？" },
];

function App() {
  const chat = useChat();
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [panel, setPanel] = useState<RightPanel>(null);
  const [overlay, setOverlay] = useState<{ title: string; url: string } | null>(null);
  const [draft, setDraft] = useState("");
  const [healthy, setHealthy] = useState<boolean | null>(null);
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null);
  const [llmConfig, setLlmConfig] = useState<LLMConfig | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [firstRunSetup, setFirstRunSetup] = useState(false);
  const [fullscreen, setFullscreen] = useState(false);
  const [theme, setTheme] = useState<"light" | "dark">(() => localStorage.getItem("adaptive-rag-theme") === "dark" ? "dark" : "light");
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    const onFsChange = () => setFullscreen(Boolean(document.fullscreenElement));
    document.addEventListener("fullscreenchange", onFsChange);
    return () => document.removeEventListener("fullscreenchange", onFsChange);
  }, []);

  function toggleFullscreen() {
    if (document.fullscreenElement) {
      void document.exitFullscreen().catch(() => {});
    } else {
      void document.documentElement.requestFullscreen?.().catch(() => {});
    }
  }

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("adaptive-rag-theme", theme);
  }, [theme]);
  useEffect(() => {
    const controller = new AbortController();
    void checkHealth(controller.signal).then((ok) => {
      if (!controller.signal.aborted) setHealthy(ok);
    });
    void getCapabilities(controller.signal).then((caps) => {
      if (!controller.signal.aborted && caps) setCapabilities(caps);
    });
    void getLLMConfig(controller.signal).then((cfg) => {
      if (controller.signal.aborted || !cfg) return;
      setLlmConfig(cfg);
      if (!cfg.configured && localStorage.getItem("adaptive-rag-llm-skipped") !== "1") {
        setFirstRunSetup(true);
        setSettingsOpen(true);
      }
    });
    return () => controller.abort();
  }, []);
  useEffect(() => {
    function onKey(event: globalThis.KeyboardEvent) {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") { event.preventDefault(); setSearchOpen(true); }
      if (event.key === "Escape") { setSearchOpen(false); setSidebarOpen(false); setPanel(null); setSettingsOpen(false); setOverlay(null); }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  function newChat() {
    chat.select(null);
    setDraft("");
    setSidebarOpen(false);
    window.setTimeout(() => inputRef.current?.focus(), 0);
  }

  function selectChat(id: string) { chat.select(id); setSidebarOpen(false); setSearchOpen(false); }
  function suggest(prompt: string) { setDraft(prompt); inputRef.current?.focus(); }
  function confirm(action: ActionProposal, messageId: string) {
    if (!chat.active) return;
    const conversationId = chat.active.id;
    void chat.send("确认执行", action.action_id).then((succeeded) => {
      if (succeeded) chat.dismissAction(conversationId, messageId);
    });
  }

  function handleContextMenu(event: React.MouseEvent<HTMLDivElement>) {
    const target = event.target as HTMLElement | null;
    if (target?.closest("input, textarea, pre, code, .markdown, .user-bubble")) return;
    event.preventDefault();
  }

  const toggleTheme = () => setTheme((prev) => prev === "light" ? "dark" : "light");
  const capTitle = capabilities
    ? `LLM: ${capabilities.llm} · 检索: ${capabilities.retriever} · 向量: ${capabilities.vector_store}${capabilities.degraded ? "（降级）" : ""}`
    : undefined;

  return <div className={`app-shell ${sidebarCollapsed ? "sidebar-collapsed" : ""}`} onContextMenu={handleContextMenu}>
    <Sidebar conversations={chat.conversations} activeId={chat.active?.id ?? null} open={sidebarOpen} onClose={() => { setSidebarOpen(false); setSidebarCollapsed(true); }} onNew={newChat} onSelect={selectChat} onRemove={chat.remove} onSearch={() => setSearchOpen(true)} onTheme={toggleTheme} onOpenPanel={() => setOverlay({ title: "知识库", url: "/api/v1/admin/panel" })} onOpenSettings={() => { setFirstRunSetup(false); setSettingsOpen(true); }} theme={theme} />
    <main className="main-panel">
      <header className="topbar">
        <button className="icon-button open-sidebar" aria-label="打开侧栏" title="打开侧栏" onClick={() => { setSidebarCollapsed(false); setSidebarOpen(true); }}><PanelLeftOpen size={18} strokeWidth={1.6} /></button>
        <span className="model-title">Adaptive RAG</span>
        <div className="topbar-right">
          <button className="icon-button" aria-label={fullscreen ? "退出全屏" : "进入全屏"} title={fullscreen ? "退出全屏" : "全屏"} onClick={toggleFullscreen}>
            {fullscreen ? <Minimize2 size={15} strokeWidth={1.6} /> : <Maximize2 size={15} strokeWidth={1.6} />}
          </button>
          <button className="icon-button theme-toggle" aria-label={theme === "light" ? "切换深色模式" : "切换浅色模式"} title={theme === "light" ? "深色模式" : "浅色模式"} onClick={toggleTheme}>
            {theme === "light" ? <Moon size={16} strokeWidth={1.6} /> : <Sun size={16} strokeWidth={1.6} />}
          </button>
          <span className={`connection-pill ${healthy === false ? "offline" : ""}`} title={capTitle}><span />{healthy === null ? "连接中" : healthy ? "已连接" : "服务未连接"}</span>
        </div>
      </header>
      {healthy === false && <div className="service-banner" role="status"><strong>暂时无法连接服务</strong><span>请确认后端已启动后重试。</span></div>}
      {chat.active ? <div className="chat-content"><MessageView conversation={chat.active} busy={chat.busy} onConfirm={confirm} onCancel={(messageId) => chat.dismissAction(chat.active!.id, messageId)} onRetry={(prompt) => void chat.send(prompt)} onOpenDocument={(documentId, section) => setPanel({ type: "doc", documentId, section })} onOpenTrace={(traceId, query, answer) => setPanel({ type: "trace", traceId, query, answer })} /></div>
        : <div className="welcome"><div className="welcome-inner"><Logo /><h1>有什么可以帮忙的？</h1><p>结合政策知识、订单查询与售后服务，在一次对话中完成回答。</p><div className="suggestions">{SUGGESTIONS.map(({ Icon, title, prompt }) => <button key={title} onClick={() => suggest(prompt)}><span className="suggestion-icon"><Icon size={16} strokeWidth={1.6} /></span><span><strong>{title}</strong><small>{prompt}</small></span><ArrowRight size={14} strokeWidth={1.6} /></button>)}</div></div></div>}
      <Composer busy={chat.busy} onSend={(message) => void chat.send(message)} onStop={chat.stop} draft={draft} onDraft={setDraft} inputRef={inputRef} />
    </main>
    {searchOpen && <SearchDialog conversations={chat.conversations} onClose={() => setSearchOpen(false)} onSelect={selectChat} />}
    {settingsOpen && <SettingsDialog
      config={llmConfig}
      firstRun={firstRunSetup}
      onClose={() => { setSettingsOpen(false); setFirstRunSetup(false); }}
      onSkip={() => { try { localStorage.setItem("adaptive-rag-llm-skipped", "1"); } catch { /* ignore */ } setSettingsOpen(false); setFirstRunSetup(false); }}
      onSaved={(cfg) => { setLlmConfig(cfg); setSettingsOpen(false); setFirstRunSetup(false); try { localStorage.setItem("adaptive-rag-llm-skipped", "1"); } catch { /* ignore */ } void getCapabilities().then((caps) => { if (caps) setCapabilities(caps); }); }}
    />}
    {panel?.type === "doc" && <DocumentDialog documentId={panel.documentId} section={panel.section} onClose={() => setPanel(null)} />}
    {panel?.type === "trace" && <TraceDialog traceId={panel.traceId} query={panel.query} onClose={() => setPanel(null)} onOpenReport={() => { try { sessionStorage.setItem(`report_answer_${panel.traceId}`, panel.answer); } catch { /* 存储不可用时报告页回退到空 */ } setOverlay({ title: "完整报告", url: `/api/v1/admin/report/${encodeURIComponent(panel.traceId)}` }); }} />}
    {overlay && <div className="page-overlay" role="dialog" aria-modal="true" aria-label={overlay.title}>
      <div className="page-overlay-bar">
        <button className="page-overlay-back" type="button" onClick={() => setOverlay(null)}>
          <ArrowLeft size={15} strokeWidth={1.8} />
          <span>返回工作台</span>
        </button>
        <span className="page-overlay-title">{overlay.title}</span>
      </div>
      <iframe className="page-overlay-frame" src={overlay.url} title={overlay.title} />
    </div>}
  </div>;
}

export default App;
