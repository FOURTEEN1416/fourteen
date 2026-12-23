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
import type { Theme } from '../../theme/tokens';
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

// ── 统一视觉解析（托盘 / 市场卡片共用，纯函数） ──────────────────────────────

/** 语义桶标识。 */
export type BucketKey =
  | 'app'
  | 'tool'
  | 'skill'
  | 'mcp'
  | 'persona'
  | 'runtime'
  | 'alarm'
  | 'study'
  | 'link'
  | 'star'
  | 'grid';

/** 视觉解析输入：市场条目 / 已安装插件 / 最近使用记录任一形态。 */
export interface VisualInput {
  id: string;
  title?: string;
  kind?: string;
  installType?: string;
  icon?: string;
}

export interface VisualSpec {
  icon: string;
  tint: keyof Theme;
  bg: keyof Theme;
}

/** 各桶主图标 / 备选图标（同桶内按 id 哈希轮换，避免相邻条目图标重复）。 */
const BUCKET_ICONS: Record<BucketKey, { primary: string; alternates: string[]; tint: keyof Theme; bg: keyof Theme }> = {
  app: { primary: 'apps-outline', alternates: ['phone-portrait-outline', 'tablet-portrait-outline'], tint: 'accent', bg: 'brandSoft' },
  tool: { primary: 'build-outline', alternates: ['hammer-outline', 'construct-outline'], tint: 'accent', bg: 'surface2' },
  skill: { primary: 'sparkles-outline', alternates: ['bulb-outline', 'color-wand-outline'], tint: 'success', bg: 'surface2' },
  mcp: { primary: 'server-outline', alternates: ['hardware-chip-outline', 'cloud-outline', 'globe-outline', 'code-slash-outline'], tint: 'accent', bg: 'accentSoft' },
  persona: { primary: 'person-outline', alternates: ['people-outline', 'heart-outline'], tint: 'her', bg: 'surfaceAlt' },
  runtime: { primary: 'settings-outline', alternates: ['cog-outline', 'clipboard-outline'], tint: 'her', bg: 'surfaceAlt' },
  alarm: { primary: 'alarm-outline', alternates: ['timer-outline', 'time-outline'], tint: 'warning', bg: 'accentSoft' },
  study: { primary: 'book-outline', alternates: ['library-outline', 'school-outline'], tint: 'success', bg: 'surface2' },
  link: { primary: 'link-outline', alternates: ['attach-outline', 'bookmark-outline'], tint: 'accent', bg: 'brandSoft' },
  star: { primary: 'star-outline', alternates: ['ribbon-outline', 'medal-outline'], tint: 'her', bg: 'accentSoft' },
  grid: { primary: 'grid-outline', alternates: ['ellipse-outline', 'folder-outline'], tint: 'accent', bg: 'accentSoft' },
};

/** id 稳定哈希（同一条目每次解析出同一变体）。 */
function hashId(id: string): number {
  let h = 0;
  for (let i = 0; i < id.length; i += 1) h = (h * 31 + id.charCodeAt(i)) % 9973;
  return h;
}

/** 按 kind / 标题 / id 分类语义桶；无法识别落 `grid` 兜底。 */
export function classifyBucket(input: VisualInput): BucketKey {
  const title = (input.title ?? '').toLowerCase();
  const hay = `${title} ${input.id} ${input.kind ?? ''}`.toLowerCase();

  switch (input.kind) {
    case 'app_link':
      return 'app';
    case 'tool':
      return 'tool';
    case 'skill':
      return 'skill';
    case 'mcp':
      return 'mcp';
    case 'runtime':
      return 'runtime';
    default:
      break;
  }

  // 「学习提醒」虽是 persona_pack，但闹钟语义优先于人物头像桶，避免与导师/角色卡片图标撞车。
  if (/提醒|闹钟|alarm|remind|clock|timer/.test(hay)) return 'alarm';
  if (input.kind === 'persona_pack') return 'persona';
  if (/学习|学术|书|课|school|book|study|course|academic|library/.test(title)) return 'study';
  if (/链接|link|http|scheme|深链|attach/.test(hay)) return 'link';
  if (/官方|精选|star|featured|推荐|ribbon|medal/.test(title)) return 'star';
  return 'grid';
}

/**
 * 统一视觉解析：有有效 URL 图标时由组件侧用 Image 渲染；
 * 无 URL 时按语义桶映射到差异明显的 Ionicons 图标与柔和底色。
 *
 * @param input 条目视觉输入
 * @param opts.recent 最近使用条目：统一用青石墨浅底 + 青石墨前景，与推荐条目颜色对区分
 */
export function appVisualFor(input: VisualInput, opts: { recent?: boolean } = {}): VisualSpec {
  const bucket = classifyBucket(input);
  const def = BUCKET_ICONS[bucket];
  const variants = [def.primary, ...def.alternates];
  const icon = variants[hashId(input.id) % variants.length];
  if (opts.recent) {
    // 最近使用统一陶土浅底 + 陶土前景，与推荐条目（青石墨 / 苔绿系）颜色对明确区分。
    return { icon, tint: 'her', bg: 'surfaceAlt' };
  }
  return { icon, tint: def.tint, bg: def.bg };
}

/** 在同一网格内分配不重复的备选图标（按桶变体顺序顺延避开已用图标，确定性可复现）。 */
export function appVisualDistinct(
  input: VisualInput,
  usedIcons: ReadonlySet<string>,
  opts: { recent?: boolean } = {},
): VisualSpec {
  const base = appVisualFor(input, opts);
  if (usedIcons.has(base.icon)) {
    const bucket = classifyBucket(input);
    const def = BUCKET_ICONS[bucket];
    const variants = [def.primary, ...def.alternates];
    const start = variants.indexOf(base.icon);
    for (let step = 1; step < variants.length; step += 1) {
      const candidate = variants[(start + step + variants.length) % variants.length];
      if (!usedIcons.has(candidate)) {
        return { ...base, icon: candidate };
      }
    }
  }
  return base;
}

/** 卡片 VM 的可拉起深链：优先 install.scheme://host，其次 homepage。 */
export function launchUriForVM(vm: CardVM): string {
  const install = vm.install;
  if (install?.scheme) {
    const host = install.host || 'open';
    return `${install.scheme}://${host}`;
  }
  return vm.homepage?.trim() ?? '';
}
