/**
 * 洞察 / 知识角色 / 记忆清空 纯模型（可单测）。
 *
 * 不放网络与 UI 状态：趋势归一化、角色清单去重、清空门槛文案都在这里收口，
 * screen 与测试共用同一套口径。
 */

import type {
  Achievement,
  DiaryEntry,
  DiaryPage,
  EmotionTrend,
  EmotionTrendPoint,
  KnowledgeCharacter,
  PsychSnapshot,
} from '../../api/insightApi';

export type { EmotionTrendPoint, KnowledgeCharacter };

/** 归一化前的原始单点（后端字段可能缺省 / 带脏值）。 */
export interface RawTrendPoint {
  day?: string;
  label?: string;
  value?: number | null;
  energy?: number | null;
}

/** 数值钳制到 -100..100；非数值回退 0。 */
export function clampTrendValue(value: unknown): number {
  if (typeof value !== 'number' || Number.isNaN(value)) return 0;
  return Math.max(-100, Math.min(100, value));
}

/**
 * 趋势归一化：
 * 1. 丢掉缺 day / value 非数值的脏点；
 * 2. 数值钳制到 [-100, 100]；
 * 3. 同一天多点取平均（value / energy 分别平均）；
 * 4. 按 day 升序，label 缺省回退 day。
 */
export function normalizeTrend(points: RawTrendPoint[]): EmotionTrendPoint[] {
  const byDay = new Map<string, { value: number[]; energy: number[]; label: string }>();
  for (const raw of points) {
    const day = String(raw?.day || '').trim();
    if (!day || typeof raw?.value !== 'number' || Number.isNaN(raw.value)) continue;
    const entry = byDay.get(day) ?? { value: [], energy: [], label: String(raw.label || day) };
    entry.value.push(clampTrendValue(raw.value));
    if (typeof raw.energy === 'number' && !Number.isNaN(raw.energy)) {
      entry.energy.push(clampTrendValue(raw.energy));
    }
    byDay.set(day, entry);
  }
  return [...byDay.entries()]
    .map(([day, entry]) => ({
      day,
      label: entry.label || day,
      value: Math.round(entry.value.reduce((a, b) => a + b, 0) / entry.value.length),
      energy:
        entry.energy.length > 0
          ? Math.round(entry.energy.reduce((a, b) => a + b, 0) / entry.energy.length)
          : undefined,
    }))
    .sort((a, b) => a.day.localeCompare(b.day));
}

// ── 后端响应适配（insights v18 BFF 原始形状 → App 视图模型）──────────
//
// 后端回包与 App 屏读的字段名不同：后端统一 `items` 信封 + 自己的字段名
// （`date/score/label`、`achievement_id/name/target/unlocked_at`、`date/summary`、
// `ocean{...}/stability/snapshots/last_updated`）。适配统一收在这里，
// 屏与 insightApi 只认 App 侧视图模型；找不到就回空 / null，不造假数据。

/** 后端情绪趋势单点（`_trend_items`）。 */
export interface BackendTrendPoint {
  date?: string;
  score?: number | null;
  label?: string;
}

/** 后端情绪趋势响应：`{"items":[...],"days":n}`。 */
export interface BackendTrendResponse {
  items?: BackendTrendPoint[];
  days?: number;
}

/** 把秒 / 毫秒 / ISO 字符串时间统一折算成 UTC 纪元秒；解析不了回退 0。 */
export function toEpochSeconds(value: unknown): number {
  if (typeof value === 'number' && Number.isFinite(value)) {
    if (value <= 0) return 0;
    return Math.floor(value > 1e12 ? value / 1000 : value);
  }
  if (typeof value === 'string' && value.trim()) {
    const ms = Date.parse(value);
    if (Number.isFinite(ms)) return Math.floor(ms / 1000);
  }
  return 0;
}

/** "YYYY-MM-DD" → 当地零点纪元秒；非法日期回退 0。 */
export function dayToEpochSeconds(day: string): number {
  const text = String(day || '').trim();
  if (!/^\d{4}-\d{2}-\d{2}$/.test(text)) return 0;
  const [y, m, d] = text.split('-').map((n) => Number(n));
  const ms = new Date(y, m - 1, d).getTime();
  return Number.isFinite(ms) ? Math.floor(ms / 1000) : 0;
}

/**
 * 情绪趋势：后端 `items[{date,score,label}]` → `{trend,days}`。
 * 后端 `score` 是 0..1 的情绪强度（非正负向），App 的 value 取 0..100 非负映射，
 * 再走 normalizeTrend 做钳制 / 同日平均 / 按天升序。
 */
export function adaptEmotionTrend(raw: BackendTrendResponse | null | undefined): EmotionTrend {
  const days = typeof raw?.days === 'number' ? raw.days : 0;
  const points: RawTrendPoint[] = (raw?.items ?? []).map((p) => ({
    day: p.date,
    label: p.label,
    value:
      typeof p.score === 'number' && Number.isFinite(p.score)
        ? Math.round(Math.max(0, Math.min(1, p.score)) * 100)
        : undefined,
  }));
  return { trend: normalizeTrend(points), days };
}

/** 后端成就项（`achievement_engine.recalculate_achievements` 投影）。 */
export interface BackendAchievement {
  achievement_id?: string;
  name?: string;
  description?: string;
  category?: string;
  target?: number | null;
  progress?: number | null;
  unlocked?: boolean;
  unlocked_at?: string | number | null;
}

/** 成就：后端 `items[{achievement_id,name,target,progress,unlocked_at}]` → `Achievement[]`。 */
export function adaptAchievements(
  raw: { items?: BackendAchievement[] } | null | undefined,
): Achievement[] {
  return (raw?.items ?? [])
    .map((a) => ({
      id: String(a.achievement_id || '').trim(),
      title: String(a.name || '').trim(),
      description: String(a.description || ''),
      unlocked_at: toEpochSeconds(a.unlocked_at),
      progress: typeof a.progress === 'number' ? a.progress : undefined,
      threshold: typeof a.target === 'number' ? a.target : undefined,
    }))
    .filter((a) => a.id.length > 0);
}

/** 后端日记条目（`_diary_entries`）：`{id,date,character_id,summary}`。 */
export interface BackendDiaryEntry {
  id?: string;
  date?: string;
  character_id?: string;
  summary?: string;
}

/** 单条日记：后端 `{id,date,character_id,summary}` → `DiaryEntry`（date→day、summary→content）。 */
export function adaptDiaryEntry(e: BackendDiaryEntry): DiaryEntry {
  const day = String(e.date || '').trim();
  return {
    id: String(e.id || '').trim(),
    day,
    title: '',
    content: String(e.summary || ''),
    ts: dayToEpochSeconds(day),
  };
}

/** 日记分页：后端 `{items,next_cursor}` → `{entries,cursor}`。 */
export function adaptDiary(
  raw: { items?: BackendDiaryEntry[]; next_cursor?: string | null } | null | undefined,
): DiaryPage {
  const entries = (raw?.items ?? []).map(adaptDiaryEntry).filter((e) => e.id.length > 0);
  return { entries, cursor: raw?.next_cursor ?? null };
}

/** 日记详情：后端 `{item}` → `DiaryEntry`；缺 item / 缺 id 返回 null。 */
export function adaptDiaryDetail(
  raw: { item?: BackendDiaryEntry } | null | undefined,
): DiaryEntry | null {
  const entry = adaptDiaryEntry(raw?.item ?? {});
  return entry.id.length > 0 ? entry : null;
}

/** 后端心理快照（`persona_extractor.fusion.profile_summary`）。 */
export interface BackendPsychSnapshot {
  status?: string;
  scope?: string;
  scope_count?: number;
  stability?: number;
  snapshots?: number;
  ocean?: Record<string, number>;
  last_updated?: string | number | null;
}

const OCEAN_LABELS: ReadonlyArray<readonly [string, string]> = [
  ['openness', '开放'],
  ['conscientiousness', '尽责'],
  ['extraversion', '外向'],
  ['agreeableness', '宜人'],
  ['neuroticism', '神经质'],
];

/**
 * 心理快照：后端 `{status, stability, snapshots, ocean{...}, last_updated}` →
 * `{summary, traits[{key,label,value}], strengths, concerns, updated_at}`。
 * 没有 ocean 数据（unavailable / insufficient_data / 尚无快照）返回 null，
 * 屏上走「快照暂时读不到」空态。summary 只复述真实统计（状态 / 稳定度 / 快照次数）。
 */
export function adaptPsychSnapshot(
  raw: BackendPsychSnapshot | null | undefined,
): PsychSnapshot | null {
  const ocean = raw?.ocean;
  if (!ocean || typeof ocean !== 'object') return null;
  const traits = OCEAN_LABELS.filter(([key]) => typeof ocean[key] === 'number' && Number.isFinite(ocean[key])).map(
    ([key, label]) => ({
      key,
      label,
      value: Math.round(Math.max(0, Math.min(1, ocean[key])) * 100),
    }),
  );
  if (traits.length === 0) return null;

  const stability =
    typeof raw?.stability === 'number' && Number.isFinite(raw.stability)
      ? Math.round(Math.max(0, Math.min(1, raw.stability)) * 100)
      : null;
  const head =
    raw?.status === 'stable'
      ? '画像已经比较稳定'
      : raw?.status === 'learning'
        ? '画像还在成型中'
        : '画像已建立';
  const parts = [stability != null ? `${head}（稳定度 ${stability}%）` : head];
  if (typeof raw?.snapshots === 'number' && raw.snapshots > 0) {
    parts.push(`累计 ${raw.snapshots} 次观察`);
  }
  return {
    summary: `${parts.join('，')}。`,
    traits,
    strengths: [],
    concerns: [],
    updated_at: toEpochSeconds(raw?.last_updated),
  };
}

/** 知识角色清单：去空 id、按 id 去重，保留名字。 */
export function resolveKnowledgeCharacters(
  input: Array<{ id: string; name: string }>,
): KnowledgeCharacter[] {
  const seen = new Set<string>();
  const out: KnowledgeCharacter[] = [];
  for (const item of input) {
    const id = String(item?.id || '').trim();
    if (!id || seen.has(id)) continue;
    seen.add(id);
    out.push({ id, name: String(item?.name || id).trim() || id });
  }
  return out;
}

// ── 记忆转发目标口径 ─────────────────────────────────────────

/**
 * 记忆转发 target_kind：屏上给用户选的是「角色 / 群」，
 * 后端 `/memories/{id}/forward` 的 ForwardBody 只认 `chat`（单聊）/ `group`。
 */
export function memoryForwardKind(kind: 'character' | 'group'): 'chat' | 'group' {
  return kind === 'group' ? 'group' : 'chat';
}

// ── 记忆清空门槛 ──────────────────────────────────────────

export type MemoryClearScope = 'all' | 'character';

export interface MemoryClearGate {
  /** all = 清空当前用户全部记忆；character = 只清指定角色。 */
  scope: MemoryClearScope;
  title: string;
  message: string;
  /** destructive 操作一律要二次确认。 */
  requireSecondConfirm: boolean;
  /** 已走过二次确认才允许真正调删除接口。 */
  allowed: boolean;
}

/**
 * 记忆清空门槛：
 * - 未选角色 → 全清空文案（既有口径：事实 + 情景全部删掉）；
 * - 选定角色 → 只清该角色记忆，文案与全清空明确区分；
 * - 两种 scope 都要二次确认；confirmed=false 时 allowed=false。
 */
export function memoryClearGate(opts: {
  characterId?: string;
  characterName?: string;
  confirmed: boolean;
}): MemoryClearGate {
  const characterId = String(opts.characterId || '').trim();
  if (!characterId) {
    return {
      scope: 'all',
      title: '清空全部记忆',
      message: '会把她记得的事实和情景全部删掉，先想清楚。删除后不可恢复。',
      requireSecondConfirm: true,
      allowed: opts.confirmed,
    };
  }
  const who = String(opts.characterName || '该角色').trim();
  return {
    scope: 'character',
    title: `清空与${who}有关的记忆`,
    message: `只删掉你和${who}之间的记忆，其他角色的内容不受影响。删除后不可恢复。`,
    requireSecondConfirm: true,
    allowed: opts.confirmed,
  };
}
