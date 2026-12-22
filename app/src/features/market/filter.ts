/**
 * 市场分区与过滤（纯函数，可脱离 RN 单测）。
 *
 * 指南 §4.1：7 个 chips = 小程序 App / 插件 / 技能 / MCP / 角色包 / 已安装 / 最近使用。
 * 「已安装」「最近使用」按本地已安装集合 / 最近使用集合判定；其余按条目 kind 过滤。
 */

import type { LocalizedText, MarketItem } from '../../api/marketApi';

export type MarketChip =
  | 'app_link'
  | 'tool'
  | 'skill'
  | 'mcp'
  | 'persona_pack'
  | 'installed'
  | 'recent';

export interface ChipDef {
  key: MarketChip;
  label: string;
  /** 对应条目 kind；installed / recent 不按 kind 过滤。 */
  kind?: string;
}

export const MARKET_CHIPS: ChipDef[] = [
  { key: 'app_link', label: '小程序 App', kind: 'app_link' },
  { key: 'tool', label: '插件', kind: 'tool' },
  { key: 'skill', label: '技能', kind: 'skill' },
  { key: 'mcp', label: 'MCP', kind: 'mcp' },
  { key: 'persona_pack', label: '角色包', kind: 'persona_pack' },
  { key: 'installed', label: '已安装' },
  { key: 'recent', label: '最近使用' },
];

/** 取多语言文本的可读兜底：zh → en → 空串。 */
export function localizedText(value: LocalizedText | string | undefined): string {
  if (value === undefined || value === null) return '';
  if (typeof value === 'string') return value;
  return value.zh || value.en || '';
}

/** kind → 中文标签（卡片 / 详情复用）。 */
export function kindLabel(kind: string | undefined): string {
  switch (kind) {
    case 'app_link':
      return '小程序 App';
    case 'tool':
      return '插件';
    case 'skill':
      return '技能';
    case 'mcp':
      return 'MCP';
    case 'persona_pack':
      return '角色包';
    case 'runtime':
      return '运行时';
    default:
      return kind || '条目';
  }
}

export interface FilterOptions {
  items: MarketItem[];
  chip: MarketChip;
  query: string;
  installedIds: ReadonlySet<string>;
  recentIds: ReadonlySet<string>;
}

/** 按分区 + 关键词过滤市场条目；关键词命中标题 / 描述 / 作者。 */
export function filterMarketItems(opts: FilterOptions): MarketItem[] {
  const q = opts.query.trim().toLowerCase();
  const chipDef = MARKET_CHIPS.find((c) => c.key === opts.chip);

  return opts.items.filter((item) => {
    if (opts.chip === 'installed' && !opts.installedIds.has(item.id)) return false;
    if (opts.chip === 'recent' && !opts.recentIds.has(item.id)) return false;
    if (chipDef?.kind && item.kind !== chipDef.kind) return false;
    if (!q) return true;
    const haystack = [
      localizedText(item.title),
      localizedText(item.summary),
      item.author || '',
      item.source || '',
    ]
      .join(' ')
      .toLowerCase();
    return haystack.includes(q);
  });
}
