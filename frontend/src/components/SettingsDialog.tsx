import { useEffect, useRef, useState, type FormEvent } from "react";
import { Check, Eye, EyeOff, RefreshCw, X } from "lucide-react";
import { fetchLLMModels, saveLLMConfig, type LLMConfig } from "../lib/api";

interface SettingsDialogProps {
  config: LLMConfig | null;
  firstRun?: boolean;
  onClose: () => void;
  onSkip?: () => void;
  onSaved: (config: LLMConfig) => void;
}

const PRESETS = [
  { id: "deepseek", name: "DeepSeek", hint: "推荐 · 默认", baseUrl: "https://api.deepseek.com", model: "deepseek-chat" },
  { id: "zhipu", name: "智谱 GLM", hint: "OpenAI 兼容", baseUrl: "https://open.bigmodel.cn/api/paas/v4", model: "glm-4-flash" },
  { id: "qwen", name: "通义千问", hint: "OpenAI 兼容", baseUrl: "https://dashscope.aliyuncs.com/compatible-mode/v1", model: "qwen-plus" },
  { id: "custom", name: "自定义接口", hint: "任意兼容地址", baseUrl: "", model: "" },
];

function matchPreset(baseUrl: string): string {
  const normalized = baseUrl.trim().replace(/\/+$/, "");
  const found = PRESETS.find((p) => p.baseUrl && normalized === p.baseUrl);
  return found ? found.id : "custom";
}

export function SettingsDialog({ config, firstRun = false, onClose, onSkip, onSaved }: SettingsDialogProps) {
  const initialBase = config?.base_url || "https://api.deepseek.com";
  const [preset, setPreset] = useState(() => matchPreset(initialBase));
  const [apiKey, setApiKey] = useState("");
  const [showKey, setShowKey] = useState(false);
  const [baseUrl, setBaseUrl] = useState(initialBase);
  const [model, setModel] = useState(config?.model || "deepseek-chat");
  const [models, setModels] = useState<string[]>([]);
  const [fetching, setFetching] = useState(false);
  const [fetchMsg, setFetchMsg] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const fetchSeqRef = useRef(0);

  async function loadModels(manual = false) {
    const trimmedUrl = baseUrl.trim();
    const trimmedKey = apiKey.trim();
    if (!trimmedUrl) {
      if (manual) setFetchMsg("请先填写 Base URL");
      return;
    }
    if (!trimmedKey && !config?.configured) {
      if (manual) setFetchMsg("请先填写 API Key");
      return;
    }
    const seq = ++fetchSeqRef.current;
    setFetching(true);
    setFetchMsg("");
    try {
      const list = await fetchLLMModels({
        base_url: trimmedUrl,
        ...(trimmedKey ? { api_key: trimmedKey } : {}),
      });
      if (seq !== fetchSeqRef.current) return;
      setModels(list);
      if (list.length === 0) {
        setFetchMsg("未返回可用模型");
      } else if (!list.includes(model.trim())) {
        setModel(list[0] ?? model);
      }
    } catch (err) {
      if (seq !== fetchSeqRef.current) return;
      setModels([]);
      if (manual) setFetchMsg(err instanceof Error ? err.message : "获取模型列表失败");
    } finally {
      if (seq === fetchSeqRef.current) setFetching(false);
    }
  }

  useEffect(() => {
    const trimmedKey = apiKey.trim();
    if (!trimmedKey || trimmedKey.length < 16 || !baseUrl.trim()) return;
    const timer = window.setTimeout(() => { void loadModels(false); }, 600);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [apiKey, baseUrl]);

  function pickPreset(item: (typeof PRESETS)[number]) {
    fetchSeqRef.current += 1;
    setFetching(false);
    setPreset(item.id);
    setError("");
    setFetchMsg("");
    setModels([]);
    if (item.baseUrl) setBaseUrl(item.baseUrl);
    if (item.model) setModel(item.model);
  }

  async function save(payload: { api_key?: string; base_url: string; model: string }) {
    setSaving(true);
    setError("");
    try {
      const updated = await saveLLMConfig(payload);
      onSaved(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败，请稍后重试。");
    } finally {
      setSaving(false);
    }
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const payload: { api_key?: string; base_url: string; model: string } = {
      base_url: baseUrl.trim() || "https://api.deepseek.com",
      model: model.trim() || "deepseek-chat",
    };
    if (apiKey.trim()) payload.api_key = apiKey.trim();
    void save(payload);
  }

  function switchOffline() {
    void save({
      api_key: "",
      base_url: baseUrl.trim() || "https://api.deepseek.com",
      model: model.trim() || "deepseek-chat",
    });
  }

  return <div className="dialog-backdrop" onMouseDown={firstRun ? onSkip : onClose}>
    <section className="settings-dialog" role="dialog" aria-modal="true" aria-label="模型配置" onMouseDown={(event) => event.stopPropagation()}>
      <div className="settings-head">
        <div>
          <div className="settings-title-row">
            <h2>模型配置</h2>
            <span className={`settings-status ${config?.configured ? "online" : ""}`}>
              <i />{config?.configured ? `在线 · ${config.model}` : "离线模式"}
            </span>
          </div>
          <p>{firstRun ? "选择供应商并填写 API Key 启用在线回答，也可直接跳过使用离线模式。" : "配置仅保存在项目根目录 .env 中，删除项目文件夹即可清理。"}</p>
        </div>
        <button className="icon-button" type="button" onClick={firstRun ? onSkip : onClose} aria-label="关闭"><X size={17} /></button>
      </div>

      <form className="settings-form" onSubmit={handleSubmit}>
        <div className="settings-section-label">选择供应商模板（OpenAI 兼容）</div>
        <div className="preset-grid">
          {PRESETS.map((item) => {
            const active = preset === item.id;
            return <button key={item.id} type="button" className={`preset-card ${active ? "active" : ""}`} onClick={() => pickPreset(item)}>
              <span><strong>{item.name}</strong><small>{item.hint}</small></span>
              {active && <Check size={14} strokeWidth={2.2} className="preset-check" />}
            </button>;
          })}
        </div>

        <label className="settings-field">
          <span>API Key</span>
          <div className="secret-wrap">
            <input
              type="text"
              className={showKey ? "" : "secret-input"}
              autoComplete="off"
              spellCheck={false}
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              placeholder={config?.api_key_masked ? `已保存（${config.api_key_masked}），留空保持不变` : "粘贴你的 API Key（如 sk-...）"}
            />
            <button type="button" className="secret-toggle" aria-label={showKey ? "隐藏密钥" : "显示密钥"} title={showKey ? "隐藏密钥" : "显示密钥"} onClick={() => setShowKey((v) => !v)}>
              {showKey ? <EyeOff size={15} /> : <Eye size={15} />}
            </button>
          </div>
        </label>

        <div className="settings-row-2">
          <label className="settings-field">
            <span>Base URL</span>
            <input
              type="text"
              value={baseUrl}
              onChange={(e) => { setBaseUrl(e.target.value); setPreset(matchPreset(e.target.value)); setModels([]); }}
              placeholder="https://api.deepseek.com"
            />
          </label>
          <label className="settings-field">
            <span className="settings-label-row">
              模型名称
              <button type="button" className="fetch-models-btn" onClick={() => void loadModels(true)} disabled={fetching}>
                <RefreshCw size={11} className={fetching ? "spin" : ""} />{fetching ? "获取中" : "获取模型"}
              </button>
            </span>
            <input
              type="text"
              value={model}
              onChange={(e) => setModel(e.target.value)}
              placeholder="deepseek-chat"
            />
          </label>
        </div>

        {fetchMsg && <p className="settings-note settings-fetch-msg">{fetchMsg}</p>}
        {models.length > 0 && <div className="model-chip-list" aria-label="可用模型列表">
          {models.map((item) => (
            <button
              key={item}
              type="button"
              className={`model-chip ${model.trim() === item ? "active" : ""}`}
              onClick={() => setModel(item)}
            >
              {item}
            </button>
          ))}
        </div>}

        {firstRun && <p className="settings-note">配置保存在项目目录 <code>.env</code> 中，后续可在左下角「模型设置」修改。</p>}
        {error && <p className="settings-error">{error}</p>}

        <div className="settings-actions">
          {config?.configured
            ? <button type="button" className="settings-clear" onClick={switchOffline} disabled={saving}>清除密钥（离线模式）</button>
            : <span />}
          <div className="settings-actions-right">
            {firstRun
              ? <button type="button" className="cancel-button" onClick={onSkip} disabled={saving}>跳过，离线模式</button>
              : <button type="button" className="cancel-button" onClick={onClose} disabled={saving}>取消</button>}
            <button type="submit" className="confirm-button" disabled={saving}>{saving ? "保存中…" : firstRun ? "保存并使用" : "保存"}</button>
          </div>
        </div>
      </form>
    </section>
  </div>;
}
