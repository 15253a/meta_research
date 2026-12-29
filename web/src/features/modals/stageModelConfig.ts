import type { EngineModelOption, RuntimeModelCatalog, StageModels } from "../../api";

export const CUSTOM_MODEL_OPTION = "__custom__";

const STAGE_KEYS: ReadonlyArray<keyof StageModels> = [
  "idea",
  "plan",
  "bundle",
  "target",
  "reasoning",
];

const MODEL_ID_MAX_LEN = 160;

export function isValidModelId(value: string): boolean {
  if (typeof value !== "string") return false;
  if (!value || value.length > MODEL_ID_MAX_LEN) return false;
  if (value !== value.trim()) return false;
  for (let i = 0; i < value.length; i += 1) {
    const code = value.charCodeAt(i);
    if (code < 32 || code === 127 || /\s/.test(value[i])) {
      return false;
    }
  }
  return true;
}

export function normalizeDiscoveredModels(
  catalog: RuntimeModelCatalog | null | undefined,
  availableStageModels?: string[],
): EngineModelOption[] {
  const seen = new Set<string>();
  const out: EngineModelOption[] = [];

  for (const item of catalog?.models ?? []) {
    if (!item || typeof item.model_id !== "string") continue;
    const id = item.model_id.trim();
    if (!isValidModelId(id) || seen.has(id)) continue;
    seen.add(id);
    out.push({
      ...item,
      model_id: id,
      display_name:
        typeof item.display_name === "string" && item.display_name.trim()
          ? item.display_name.trim()
          : id,
    });
  }

  for (const raw of availableStageModels ?? []) {
    if (typeof raw !== "string") continue;
    const id = raw.trim();
    if (!isValidModelId(id) || seen.has(id)) continue;
    seen.add(id);
    out.push({ model_id: id, display_name: id });
  }

  return out;
}

export function isCustomModelValue(
  value: string,
  discovered: EngineModelOption[],
): boolean {
  if (!discovered.length) return true;
  return !discovered.some((option) => option.model_id === value);
}

export function describeEngineHeader(
  catalog: RuntimeModelCatalog | null | undefined,
): string {
  if (!catalog) return "当前执行引擎";
  const name = catalog.engine_display_name?.trim() || catalog.engine_id || "当前执行引擎";
  if (catalog.observed_version) {
    return `${name} · v${catalog.observed_version}`;
  }
  return name;
}

export function describeCatalogDegradedNotice(
  catalog: RuntimeModelCatalog | null | undefined,
): string | null {
  if (!catalog?.degraded) return null;
  if (catalog.source === "cache" && catalog.models.length > 0) {
    return "在线模型探测暂不可用，当前显示最近一次缓存的模型列表；你也可以刷新重试或直接输入自定义模型标识。";
  }
  return "当前未能在线获取模型列表，已保留当前已配置模型；可点击刷新重试，或直接输入任意自定义模型标识保存。";
}

export function validateStageModels(
  models: StageModels | undefined,
): { valid: boolean; invalidStages: Array<keyof StageModels> } {
  if (!models) {
    return { valid: true, invalidStages: [] };
  }
  const invalidStages: Array<keyof StageModels> = [];
  for (const stage of STAGE_KEYS) {
    if (!isValidModelId(models[stage] ?? "")) {
      invalidStages.push(stage);
    }
  }
  return { valid: invalidStages.length === 0, invalidStages };
}
