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
  source?: string;
  install?: MarketItem['install'];
  permissions?: string[];
  expose?: MarketItem['expose'];
  instructions?: MarketItem['instructions'];
  license?: string;
  repository?: MarketRepository;
  homepage?: string;
}

/**
 * 由市场条目构建卡片 VM；已安装插件 / 最近使用记录用于补齐状态与图标。
 */
export function buildCardVM(
  item: MarketItem,
  installed?: InstalledPlugin,
  recent?: RecentApp,
): CardVM {
  return {
    id: item.id,
    title: localizedText(item.title),
    summary: localizedText(item.summary),
    author: item.author || installed?.source || '',
    version: item.version || installed?.version || '',
    kind: item.kind,
    icon: item.icon ?? recent?.icon,
    installed: Boolean(installed),
    enabled: installed ? installed.enabled : false,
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
