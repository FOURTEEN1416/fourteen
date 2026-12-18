/**
 * 设置三域纯逻辑（可单测）：分组、正文兜底、置信度归一、图标名映射。
 * 不放网络与 UI 状态，方便 __tests__ 直跑。
 */

import { Ionicons } from '@expo/vector-icons';

import type { MemoryBankItem, PluginItem } from '../../shared/contracts';

type IconName = keyof typeof Ionicons.glyphMap;

export interface PluginGroup {
  category: string;
  items: PluginItem[];
}

/** 按 category 稳定分组，保持接口返回顺序；空类别归到「其他」。 */
export function groupPluginsByCategory(plugins: PluginItem[]): PluginGroup[] {
  const order: string[] = [];
  const map = new Map<string, PluginItem[]>();
  for (const plugin of plugins) {
    const key = plugin.category?.trim() || '其他';
    let bucket = map.get(key);
    if (!bucket) {
      bucket = [];
      map.set(key, bucket);
      order.push(key);
    }
    bucket.push(plugin);
  }
  return order.map((category) => ({ category, items: map.get(category) ?? [] }));
}

/** 记忆正文兜底：text 优先，旧条目只有 fact 时回退 fact。 */
export function memoryDisplayText(m: MemoryBankItem): string {
  return m.text || m.fact || '';
}

/** 置信度归一到 0–100 整数；空值 / NaN 归 0。 */
export function confidencePercent(c: number | undefined | null): number {
  if (c == null || Number.isNaN(c)) return 0;
  return Math.round(Math.max(0, Math.min(1, c)) * 100);
}

/** 后端常用能力 id → Ionicons 名映射；未知值兜底网格图标。 */
const ICON_ALIASES: Record<string, IconName> = {
  weather: 'partly-sunny-outline',
  search: 'search-outline',
  calendar: 'calendar-outline',
  reminder: 'alarm-outline',
  voice: 'mic-outline',
  storyline: 'book-outline',
  proactive: 'chatbubbles-outline',
  module_call: 'call-outline',
  module_note: 'create-outline',
  module_open_app: 'open-outline',
  module_reminder: 'alarm-outline',
  module_share: 'share-social-outline',
};

export function pluginIconName(icon?: string): IconName {
  if (!icon) return 'apps-outline';
  const aliased = ICON_ALIASES[icon];
  if (aliased) return aliased;
  // 后端直接下发 Ionicons 名时透传；拼不出来兜底网格。
  return icon in Ionicons.glyphMap ? (icon as IconName) : 'apps-outline';
}
