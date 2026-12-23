/**
 * 市场与已安装插件（App BFF）。
 *
 * 契约来自施工指南 §4.2 / §9.1：
 *  - GET  /api/app/v1/market/index?q=&kind=&source= → 市场索引（联邦源聚合，客户端只读）
 *  - GET  /api/app/v1/plugins                          → 已安装插件清单
 *  - POST /api/app/v1/plugins/install                  → 安装
 *  - POST /api/app/v1/plugins/{id}/enable|disable      → 启用 / 禁用
 *  - DELETE /api/app/v1/plugins/{id}                   → 卸载
 *
 * 字段以指南 §3.1 / §4.2 放宽建模：后端缺省为空，联调后再收紧。
 * 页面只调这里的函数，不在 feature 里拼 URL。
 */

import { request } from './client';

const V1 = '/api/app/v1';

/** 市场条目类型（与指南 §1 对齐）。 */
export type MarketKind =
  | 'app_link'
  | 'tool'
  | 'mcp'
  | 'skill'
  | 'persona_pack'
  | 'runtime'
  | string;

/** 多语言文本：`{ zh, en }` 或纯字符串。 */
export interface LocalizedText {
  zh?: string;
  en?: string;
}

export type MarketInstallType =
  | 'deep_link'
  | 'http_mcp'
  | 'bundle'
  | 'skill_zip'
  | 'persona_card'
  | 'builtin'
  | string;

export interface MarketInstall {
  type: MarketInstallType;
  scheme?: string;
  host?: string;
  package?: string;
  fallback_url?: string;
  source_url?: string;
  config?: Record<string, unknown>;
}

export interface MarketExpose {
  mcp_servers?: string[];
  tools?: string[];
}

export interface MarketInstruction {
  pattern?: string;
  description?: string;
  handler?: string;
}

export interface MarketRepository {
  url?: string;
  directory?: string;
}

export interface MarketItem {
  id: string;
  kind: MarketKind;
  title: LocalizedText | string;
  summary?: LocalizedText | string;
  icon?: string;
  author?: string;
  homepage?: string;
  repository?: MarketRepository;
  version?: string;
  license?: string;
  source?: string;
  install?: MarketInstall;
  permissions?: string[];
  expose?: MarketExpose;
  instructions?: MarketInstruction[];
  /** 可直接拉起的深链（scheme://host?…）；后端缺省时由 install.scheme 推导。 */
  launch_uri?: string;
}

export interface MarketIndex {
  schema?: string;
  generated_at?: string;
  sources?: unknown[];
  items: MarketItem[];
}

/** 已安装插件（指南 §9.1）。 */
export interface InstalledPlugin {
  id: string;
  kind: string;
  name: string;
  enabled: boolean;
  version?: string;
  source?: string;
  install_type?: string;
  permissions?: string[];
  expose?: MarketExpose;
}

export interface InstalledList {
  items: InstalledPlugin[];
}

/** 拉取市场索引；查询条件由后端过滤，客户端再做一次兜底过滤。 */
export function getMarketIndex(params: { q?: string; kind?: string; source?: string } = {}): Promise<MarketIndex> {
  return request<MarketIndex>(`${V1}/market/index`, {
    query: { q: params.q, kind: params.kind, source: params.source },
  });
}

/** 市场索引本地复用缓存 TTL（ms）：托盘 / 市场页共享，避免每次 recent 变化重拉。 */
const INDEX_CACHE_TTL = 120_000;
let indexCache: { at: number; payload: MarketIndex } | null = null;

/** 读缓存命中的市场索引；未命中 / 过期返回 null。 */
export function readCachedMarketIndex(): MarketIndex | null {
  if (!indexCache) return null;
  if (Date.now() - indexCache.at > INDEX_CACHE_TTL) return null;
  return indexCache.payload;
}

/**
 * 拉取市场索引并复用短 TTL 缓存。`force = true` 绕过缓存强刷；
 * 成功后写缓存，失败不清空旧缓存（界面仍可展示上次内容）。
 */
export async function getCachedMarketIndex(force = false): Promise<MarketIndex> {
  if (!force) {
    const cached = readCachedMarketIndex();
    if (cached) return cached;
  }
  const payload = await getMarketIndex();
  indexCache = { at: Date.now(), payload };
  return payload;
}

/** 安装 / 启停 / 卸载后调用，作废本地索引缓存，下次重新拉取。 */
export function invalidateMarketIndexCache(): void {
  indexCache = null;
}

/**
 * 由市场条目推导可拉起深链：优先显式 `launch_uri`，其次 `install.scheme://host`，
 * 再次 `homepage`；都没有返回空串（不可拉起）。
 */
export function itemLaunchUri(item: Pick<MarketItem, 'install' | 'homepage' | 'launch_uri'>): string {
  if (item.launch_uri && item.launch_uri.trim()) return item.launch_uri.trim();
  const install = item.install;
  if (install?.scheme) {
    const host = install.host || 'open';
    return `${install.scheme}://${host}`;
  }
  return item.homepage?.trim() ?? '';
}

/** 已安装插件清单。 */
export function getInstalledPlugins(): Promise<InstalledList> {
  return request<InstalledList>(`${V1}/plugins`);
}

/** 安装请求体（指南 §4.3 六种 install.type）。 */
export interface InstallPluginPayload {
  id: string;
  kind: string;
  install_type: string;
  source_url?: string;
  config?: Record<string, unknown>;
  /** 清单透传字段：安装 / 更新时一并回写，避免描述、版本、能力面丢失。 */
  name?: string;
  title?: LocalizedText | string;
  description?: string;
  version?: string;
  permissions?: string[];
  install?: MarketInstall;
  expose?: MarketExpose;
}

export function installPlugin(payload: InstallPluginPayload): Promise<{ item?: InstalledPlugin; [key: string]: unknown }> {
  return request(`${V1}/plugins/install`, { method: 'POST', body: payload });
}

export function enablePlugin(id: string): Promise<{ item?: InstalledPlugin; [key: string]: unknown }> {
  return request(`${V1}/plugins/${encodeURIComponent(id)}/enable`, { method: 'POST', body: {} });
}

export function disablePlugin(id: string): Promise<{ item?: InstalledPlugin; [key: string]: unknown }> {
  return request(`${V1}/plugins/${encodeURIComponent(id)}/disable`, { method: 'POST', body: {} });
}

export function uninstallPlugin(id: string): Promise<unknown> {
  return request(`${V1}/plugins/${encodeURIComponent(id)}`, { method: 'DELETE' });
}

/** 保存插件配置（PUT /plugins/{id}/config）；后端契约：body.config 为字典。 */
export function savePluginConfig(
  id: string,
  config: Record<string, unknown>,
): Promise<{ ok: boolean; id: string; config: Record<string, unknown> }> {
  return request(`${V1}/plugins/${encodeURIComponent(id)}/config`, {
    method: 'PUT',
    body: { config },
  });
}
