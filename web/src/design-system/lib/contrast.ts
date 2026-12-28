/** Exact W3C WCAG 2.1 relative luminance and contrast ratio calculator for hex colors. */
export function hexToRgb(hex: string): [number, number, number] {
  const cleaned = hex.trim().replace(/^#/, "");
  const expanded =
    cleaned.length === 3
      ? cleaned
          .split("")
          .map((ch) => ch + ch)
          .join("")
      : cleaned;
  if (!/^[0-9a-fA-F]{6}$/.test(expanded)) {
    throw new Error(`Invalid hex color: ${hex}`);
  }
  const value = Number.parseInt(expanded, 16);
  return [(value >> 16) & 255, (value >> 8) & 255, value & 255];
}

export function relativeLuminance(hex: string): number {
  const [r, g, b] = hexToRgb(hex).map((channel) => {
    const s = channel / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrastRatio(fgHex: string, bgHex: string): number {
  const l1 = relativeLuminance(fgHex);
  const l2 = relativeLuminance(bgHex);
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

export function formatContrastRatio(fgHex: string, bgHex: string): string {
  return `${contrastRatio(fgHex, bgHex).toFixed(2)}:1`;
}

export type TokenContrastPair = {
  id: string;
  label: string;
  fg: string;
  bg: string;
  hoverFg?: string;
  hoverBg?: string;
};

/**
 * Authoritative Lumen Workspace 2.0 palette contrast matrix covering all ink tiers,
 * Lumen Navy & Ultraviolet CTAs, 4-stage spectrum labels, and strict MR semantic tokens.
 */
export const MR_TOKEN_CONTRAST_MATRIX: readonly TokenContrastPair[] = [
  { id: "ink-on-surface", label: "主墨水 / 纯白主卡", fg: "#172033", bg: "#FFFFFF" },
  { id: "ink-secondary-on-surface", label: "次墨水 / 纯白主卡", fg: "#3E4A61", bg: "#FFFFFF" },
  { id: "ink-muted-on-surface", label: "辅助墨水 / 纯白主卡", fg: "#58647C", bg: "#FFFFFF" },
  { id: "ink-muted-on-canvas", label: "辅助墨水 / 薄雾画布", fg: "#58647C", bg: "#F4F6FB" },
  { id: "ink-muted-on-subtle", label: "辅助墨水 / 内嵌浅槽", fg: "#58647C", bg: "#F7F9FD" },
  {
    id: "ink-muted-on-muted",
    label: "辅助墨水 / 控件底轨",
    fg: "#58647C",
    bg: "#EEF1F8",
    hoverFg: "#172033",
    hoverBg: "#E5EAF4",
  },
  {
    id: "navy-primary",
    label: "主交互墨蓝按钮（Lumen）",
    fg: "#FFFFFF",
    bg: "#172033",
    hoverFg: "#FFFFFF",
    hoverBg: "#2B3752",
  },
  {
    id: "accent-brand",
    label: "品牌紫外实心强调",
    fg: "#FFFFFF",
    bg: "#5349D6",
    hoverFg: "#FFFFFF",
    hoverBg: "#443AC2",
  },
  {
    id: "accent-soft",
    label: "薰衣草紫外柔底标签",
    fg: "#4F46C5",
    bg: "#EEEDFF",
    hoverFg: "#3F36B0",
    hoverBg: "#E3E1FD",
  },
  {
    id: "btn-caution-solid",
    label: "高权实心暖琥珀金按钮",
    fg: "#FFFFFF",
    bg: "#9A4E07",
    hoverFg: "#FFFFFF",
    hoverBg: "#7D3E05",
  },
  {
    id: "btn-danger-solid",
    label: "高权实心珊瑚砖红按钮",
    fg: "#FFFFFF",
    bg: "#9E2F2B",
    hoverFg: "#FFFFFF",
    hoverBg: "#80221F",
  },
  { id: "stage-idea", label: "01 Idea · 研究思路", fg: "#156E61", bg: "#EFF9F7" },
  { id: "stage-plan", label: "02 Plan · 研究计划", fg: "#2656A3", bg: "#EFF5FE" },
  { id: "stage-bundle", label: "03 Bundle · 执行与证据", fg: "#5344A8", bg: "#F2F0FF" },
  { id: "stage-reasoning", label: "04 Reasoning · 研究判断", fg: "#8E4D20", bg: "#FFF5EE" },
  {
    id: "sem-committed",
    label: "已交付 / 已完成（翡翠森绿）",
    fg: "#156B54",
    bg: "#E9F6F1",
    hoverFg: "#105542",
    hoverBg: "#DAF0E8",
  },
  {
    id: "sem-running",
    label: "运行中 / 推进中（翡翠青蓝）",
    fg: "#0E6378",
    bg: "#EAF6FA",
    hoverFg: "#0A4E60",
    hoverBg: "#DCF0F6",
  },
  {
    id: "sem-pending",
    label: "等待授权 / 协调 / 启动（清冷雾岩蓝 · 非红）",
    fg: "#385274",
    bg: "#EEF3FA",
    hoverFg: "#2A3F5B",
    hoverBg: "#E1EAF5",
  },
  {
    id: "sem-semantic-barrier",
    label: "科学障碍（薰衣草紫灰 · 非红）",
    fg: "#59458A",
    bg: "#F3F0FA",
    hoverFg: "#463570",
    hoverBg: "#E9E3F6",
  },
  {
    id: "sem-technical-blocker",
    label: "执行遇阻 / 权威阻塞（珊瑚砖红）",
    fg: "#9E2F2B",
    bg: "#FDF1F0",
    hoverFg: "#80221F",
    hoverBg: "#FAE2E0",
  },
  {
    id: "sem-cancelled",
    label: "已取消 / 已失效（冷石板灰）",
    fg: "#4B566B",
    bg: "#F0F2F7",
    hoverFg: "#384152",
    hoverBg: "#E4E8F0",
  },
  {
    id: "sem-escalation",
    label: "上层协调（中性雾蓝 · 非红）",
    fg: "#3A516B",
    bg: "#EFF4F9",
    hoverFg: "#2B3E54",
    hoverBg: "#E2EBF4",
  },
  {
    id: "sem-caution",
    label: "待确认结题 / 高风险警示（暖琥珀金）",
    fg: "#8A4A08",
    bg: "#FEF6E6",
    hoverFg: "#6F3A05",
    hoverBg: "#FBECC8",
  },
];
