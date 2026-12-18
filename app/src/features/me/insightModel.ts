/**
 * 洞察 / 知识角色 / 记忆清空 纯模型（可单测）。
 *
 * 不放网络与 UI 状态：趋势归一化、角色清单去重、清空门槛文案都在这里收口，
 * screen 与测试共用同一套口径。
 */

import type { EmotionTrendPoint, KnowledgeCharacter } from '../../api/insightApi';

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
