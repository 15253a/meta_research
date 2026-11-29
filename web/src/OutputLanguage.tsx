import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { fetchPreferences, savePreferences, type OutputLanguage } from "./api";
import "./research-library.css";

const LanguageContext = createContext<{
  language: OutputLanguage;
  busy: boolean;
  error: boolean;
  change: (language: OutputLanguage) => Promise<void>;
  codexFastMode: boolean;
  fastModeBusy: boolean;
  fastModeError: boolean;
  changeCodexFastMode: (enabled: boolean) => Promise<void>;
}>({
  language: "zh",
  busy: false,
  error: false,
  change: async () => undefined,
  codexFastMode: true,
  fastModeBusy: false,
  fastModeError: false,
  changeCodexFastMode: async () => undefined,
});

export function OutputLanguageProvider({ children }: { children: ReactNode }) {
  const [language, setLanguage] = useState<OutputLanguage>("zh");
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState(false);
  const [codexFastMode, setCodexFastMode] = useState(true);
  const [fastModeBusy, setFastModeBusy] = useState(true);
  const [fastModeError, setFastModeError] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    fetchPreferences(controller.signal).then(value => {
      if (value.output_language !== "zh" && value.output_language !== "en") throw new Error("output_language_invalid");
      if (!controller.signal.aborted) {
        setLanguage(value.output_language);
        if (typeof value.codex_fast_mode === "boolean") setCodexFastMode(value.codex_fast_mode);
      }
    }).catch(() => {
      if (!controller.signal.aborted) {
        setError(true);
        setFastModeError(true);
      }
    }).finally(() => {
      if (!controller.signal.aborted) {
        setBusy(false);
        setFastModeBusy(false);
      }
    });
    return () => controller.abort();
  }, []);
  async function change(value: OutputLanguage) {
    setBusy(true); setError(false);
    try {
      const saved = await savePreferences({ output_language: value });
      if (saved.output_language !== "zh" && saved.output_language !== "en") throw new Error("output_language_invalid");
      setLanguage(saved.output_language);
      if (typeof saved.codex_fast_mode === "boolean") setCodexFastMode(saved.codex_fast_mode);
    }
    catch { setError(true); }
    finally { setBusy(false); }
  }
  async function changeCodexFastMode(enabled: boolean) {
    setFastModeBusy(true); setFastModeError(false);
    try {
      const saved = await savePreferences({ codex_fast_mode: enabled });
      setCodexFastMode(typeof saved.codex_fast_mode === "boolean" ? saved.codex_fast_mode : enabled);
      if (saved.output_language === "zh" || saved.output_language === "en") setLanguage(saved.output_language);
    }
    catch { setFastModeError(true); }
    finally { setFastModeBusy(false); }
  }
  return <LanguageContext.Provider value={{ language, busy, error, change, codexFastMode, fastModeBusy, fastModeError, changeCodexFastMode }}>{children}</LanguageContext.Provider>;
}
export const useOutputLanguage = () => useContext(LanguageContext);
export function CodexFastModeSetting() {
  const { language, codexFastMode, fastModeBusy, fastModeError, changeCodexFastMode } = useOutputLanguage();
  return <div className="codex-fast-mode-setting">
    <label className="codex-fast-mode-toggle">
      <input
        type="checkbox"
        role="switch"
        aria-checked={codexFastMode}
        checked={codexFastMode}
        disabled={fastModeBusy}
        aria-label="Codex Fast 快速通道"
        onChange={event => void changeCodexFastMode(event.target.checked)}
      />
      <span>
        <strong>Codex Fast 快速通道</strong>
        <small>默认开启（<code>service_tier=&quot;fast&quot;</code>），仅对后续新发起的 Codex 轮次生效；关闭后恢复标准优先级。</small>
      </span>
    </label>
    {fastModeError ? <small className="codex-fast-mode-error" role="alert">{language === "zh" ? "无法读取或保存 Codex Fast 设置，请重试。" : "Codex Fast setting unavailable. Please retry."}</small> : null}
  </div>;
}
export function OutputLanguageControl({ floating = false }: { floating?: boolean }) {
  const { language, busy, error, change } = useOutputLanguage();
  return <div className={floating ? "output-language-control floating" : "output-language-control"}>
    <label><span>语言 / Language</span><select aria-label="输出语言 / Output language" value={language} disabled={busy} onChange={event => void change(event.target.value as OutputLanguage)}>
      <option value="zh">中文</option><option value="en">English</option>
    </select></label>
    {error ? <small role="alert">{language === "zh" ? "无法读取或保存语言设置，请重新选择。" : "Language settings unavailable. Please choose again."}</small> : null}
  </div>;
}
