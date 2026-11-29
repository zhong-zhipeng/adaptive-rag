import type { Capabilities, ChatRequest, StreamEvent } from "../types";
import { SseDecoder } from "./sse";

const API_BASE = import.meta.env.VITE_API_BASE ?? "";

export async function checkHealth(signal?: AbortSignal): Promise<boolean> {
  try {
    const response = await fetch(`${API_BASE}/api/v1/health`, { signal });
    return response.ok;
  } catch {
    return false;
  }
}

export async function getCapabilities(signal?: AbortSignal): Promise<Capabilities | null> {
  try {
    const response = await fetch(`${API_BASE}/api/v1/capabilities`, { signal });
    return response.ok ? await response.json() as Capabilities : null;
  } catch {
    return null;
  }
}

export interface LLMConfig {
  configured: boolean;
  api_key_masked: string;
  base_url: string;
  model: string;
}

export async function getLLMConfig(signal?: AbortSignal): Promise<LLMConfig | null> {
  try {
    const response = await fetch(`${API_BASE}/api/v1/admin/llm-config`, { signal });
    return response.ok ? await response.json() as LLMConfig : null;
  } catch {
    return null;
  }
}

export async function saveLLMConfig(payload: {
  api_key?: string;
  base_url: string;
  model: string;
}): Promise<LLMConfig> {
  const response = await fetch(`${API_BASE}/api/v1/admin/llm-config`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) throw new Error(`保存失败（HTTP ${response.status}）`);
  return await response.json() as LLMConfig;
}

export async function fetchLLMModels(payload: {
  api_key?: string;
  base_url: string;
}): Promise<string[]> {
  const response = await fetch(`${API_BASE}/api/v1/admin/llm-models`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    let message = `获取失败（HTTP ${response.status}）`;
    try {
      const body = await response.json() as { detail?: string };
      if (body.detail) message = body.detail;
    } catch { /* ignore */ }
    throw new Error(message);
  }
  const data = await response.json() as { models?: string[] };
  return Array.isArray(data.models) ? data.models : [];
}

export async function getDocumentText(
  documentId: string,
  signal?: AbortSignal,
): Promise<{ document_id: string; content: string; error?: string }> {
  const response = await fetch(
    `${API_BASE}/api/v1/admin/knowledge/${encodeURIComponent(documentId)}/text`,
    { signal },
  );
  if (!response.ok) throw new Error(`文档加载失败（HTTP ${response.status}）`);
  return await response.json();
}

export interface TracePayloadGroup {
  title: string;
  type: "text" | "list" | "table";
  text?: string;
  items?: string[];
  columns?: string[];
  rows?: string[][];
}

export interface TraceStep {
  time: string;
  stage: string;
  detail: string;
  duration: string;
  kind: string;
  payload?: { groups: TracePayloadGroup[] } | null;
}

export interface TraceReplay {
  trace_id: string;
  count: number;
  summary: {
    query: string;
    strategy: string;
    intent: string;
    latency_ms: string;
    llm_calls: string;
    tokens: string;
  };
  steps: TraceStep[];
}

export async function getTrace(
  traceId: string,
  signal?: AbortSignal,
): Promise<TraceReplay> {
  const response = await fetch(
    `${API_BASE}/api/v1/admin/trace/${encodeURIComponent(traceId)}`,
    { signal },
  );
  if (!response.ok) throw new Error(`Trace 加载失败（HTTP ${response.status}）`);
  return await response.json() as TraceReplay;
}

export async function streamChat(
  payload: ChatRequest,
  onEvent: (event: StreamEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const response = await fetch(`${API_BASE}/api/v1/chat/stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify(payload),
    signal,
  });
  if (!response.ok) {
    let message = response.status >= 500
      ? "服务暂时不可用，请稍后重试。"
      : `请求失败（HTTP ${response.status}）`;
    try {
      const error: unknown = await response.json();
      if (typeof error === "object" && error !== null && "message" in error) {
        const detail = String(error.message);
        message = detail === "internal error" ? "服务暂时不可用，请稍后重试。" : detail;
      }
  } catch { /* Use the HTTP status when no JSON error body is available. */ }
    throw new Error(message);
  }
  if (!response.body) throw new Error("浏览器不支持流式响应");

  const reader = response.body.getReader();
  const decoder = new SseDecoder();
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      for (const event of decoder.feed(value)) onEvent(event);
    }
    for (const event of decoder.finish()) onEvent(event);
  } finally {
    reader.releaseLock();
  }
}
