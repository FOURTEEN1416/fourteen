/**
 * 市场条目 → 统一卡片视图模型（纯函数，可脱离 RN 单测）。
 *
 * 市场索引条目、已安装插件、最近使用记录三种来源在这里归一成同一个 CardVM，
 * 供列表卡片与详情弹层共用；字段缺省回退，不编造数据。
 */

import type {
  InstalledPlugin,
  MarketItem,
  MarketRepository,
} from '../../api/marketApi';
import type { RecentApp } from './recentApps';
import { localizedText } from './filter';

export interface CardVM {
  id: string;
  title: string;
  summary: string;
  author: string;
  version: string;
  kind: string;
  icon?: string;
  installed: boolean;
  enabled: boolean;
  /** 市场索引版本高于已安装版本时为 true，可走「更新」重装。 */
  updateAvailable: boolean;
  source?: string;
  install?: MarketItem['install'];
  permissions?: string[];
  expose?: MarketItem['expose'];
  instructions?: MarketItem['instructions'];
  license?: string;
  repository?: MarketRepository;
  homepage?: string;
}

/** 解析版本号为数字段数组；非数字段按 0 处理，缺省段补齐对齐。 */
export function parseVersion(version: string | undefined): number[] {
  const parts = String(version ?? '').split('.').map((p) => {
    const n = Number.parseInt(p, 10);
    return Number.isNaN(n) ? 0 : n;
  });
  return parts.length > 0 ? parts : [0];
}

/**
 * 语义版本比较：a > b 返回 1，相等 0，a < b 返回 -1。
 * 段数不齐时按 0 补齐；非数字段不参与大小比较。
 */
export function compareVersions(a: string | undefined, b: string | undefined): number {
  const va = parseVersion(a);
  const vb = parseVersion(b);
  const len = Math.max(va.length, vb.length);
  for (let i = 0; i < len; i += 1) {
    const x = va[i] ?? 0;
    const y = vb[i] ?? 0;
    if (x !== y) return x > y ? 1 : -1;
  }
  return 0;
}

/** 市场版本是否高于已安装版本（可更新）。 */
export function isUpdateAvailable(
  marketVersion: string | undefined,
  installedVersion: string | undefined,
): boolean {
  if (!marketVersion) return false;
  if (!installedVersion) return true;
  return compareVersions(marketVersion, installedVersion) > 0;
}

/**
 * 由市场条目构建卡片 VM；已安装插件 / 最近使用记录用于补齐状态与图标。
 */
export function buildCardVM(
  item: MarketItem,
  installed?: InstalledPlugin,
  recent?: RecentApp,
): CardVM {
  const version = item.version || installed?.version || '';
  return {
    id: item.id,
    title: localizedText(item.title),
    summary: localizedText(item.summary),
    author: item.author || installed?.source || '',
    version,
    kind: item.kind,
    icon: item.icon ?? recent?.icon,
    installed: Boolean(installed),
    enabled: installed ? installed.enabled : false,
    updateAvailable: isUpdateAvailable(item.version, installed?.version),
    source: item.source ?? installed?.source,
    install: item.install,
    permissions: item.permissions ?? installed?.permissions,
    expose: item.expose ?? installed?.expose,
    instructions: item.instructions,
    license: item.license,
    repository: item.repository,
    homepage: item.homepage,
  };
}
