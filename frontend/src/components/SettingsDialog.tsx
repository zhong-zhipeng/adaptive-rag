import { useState, type FormEvent } from "react";
import { X } from "lucide-react";
import { saveLLMConfig, type LLMConfig } from "../lib/api";

interface SettingsDialogProps {
  config: LLMConfig | null;
  firstRun?: boolean;
  onClose: () => void;
  onSkip?: () => void;
  onSaved: (config: LLMConfig) => void;
}

export function SettingsDialog({ config, firstRun = false, onClose, onSkip, onSaved }: SettingsDialogProps) {
  const [apiKey, setApiKey] = useState("");
  const [baseUrl, setBaseUrl] = useState(config?.base_url || "https://api.deepseek.com");
  const [model, setModel] = useState(config?.model || "deepseek-chat");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      const payload: { api_key?: string; base_url: string; model: string } = {
        base_url: baseUrl.trim() || "https://api.deepseek.com",
        model: model.trim() || "deepseek-chat",
      };
      if (apiKey.trim()) payload.api_key = apiKey.trim();
      const updated = await saveLLMConfig(payload);
      onSaved(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败，请稍后重试。");
    } finally {
      setSaving(false);
    }
  }

  return <div className="dialog-backdrop" onMouseDown={firstRun ? onSkip : onClose}>
    <section className="settings-dialog" role="dialog" aria-modal="true" aria-label="模型设置" onMouseDown={(event) => event.stopPropagation()}>
      <div className="settings-head">
        <div>
          <h2>模型配置</h2>
          <p>{firstRun ? "填写 API Key 可启用在线模型，也可以直接跳过使用离线模式。" : "当前配置保存在项目根目录 .env 中，删除项目即清理。"}</p>
        </div>
        <button className="icon-button" type="button" onClick={firstRun ? onSkip : onClose} aria-label="关闭"><X size={17} /></button>
      </div>
      <form className="settings-form" onSubmit={(e) => void handleSubmit(e)}>
        <label className="settings-field">
          <span>API Key</span>
          <input
            type="text"
            className="secret-input"
            autoComplete="off"
            spellCheck={false}
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
            placeholder={config?.api_key_masked ? `已配置（${config.api_key_masked}），留空保持不变` : "sk-..."}
          />
        </label>
        <label className="settings-field">
          <span>Base URL</span>
          <input
            type="text"
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
            placeholder="https://api.deepseek.com"
          />
        </label>
        <label className="settings-field">
          <span>模型名称</span>
          <input
            type="text"
            value={model}
            onChange={(e) => setModel(e.target.value)}
            placeholder="deepseek-chat"
          />
        </label>
        {firstRun && <p className="settings-note">配置保存在项目目录 <code>.env</code> 中，后续可在左下角「模型设置」修改。</p>}
        {error && <p className="settings-error">{error}</p>}
        <div className="settings-actions">
          {firstRun
            ? <button type="button" className="cancel-button" onClick={onSkip} disabled={saving}>跳过，使用离线模式</button>
            : <button type="button" className="cancel-button" onClick={onClose} disabled={saving}>取消</button>}
          <button type="submit" className="confirm-button" disabled={saving}>{saving ? "保存中…" : firstRun ? "保存并使用" : "保存"}</button>
        </div>
      </form>
    </section>
  </div>;
}
