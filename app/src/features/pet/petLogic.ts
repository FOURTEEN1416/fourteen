/**
 * 桌宠 · 纯逻辑（无 React / 无动画依赖，便于单测）。
 *
 * 状态机：发呆 → 看书 → 听歌 → 睡觉 → 聊天 → 循环；
 * 每种状态配一组短句，按种子确定性抽取，避免每次点击乱跳。
 */

export type PetMood = 'idle' | 'reading' | 'music' | 'sleeping' | 'chatting';

export const PET_MOOD_ORDER: PetMood[] = ['idle', 'reading', 'music', 'sleeping', 'chatting'];

export const PET_MOOD_LABEL: Record<PetMood, string> = {
  idle: '发呆',
  reading: '看书',
  music: '听歌',
  sleeping: '睡觉',
  chatting: '聊天',
};

export interface PetPosition {
  x: number;
  y: number;
}

export interface PetPrefs {
  /** 桌宠总开关（默认关，用户主动开启） */
  enabled: boolean;
  /** 收起为小图标（不卸载，可展开） */
  minimized: boolean;
  mood: PetMood;
  /** 当前气泡短句（空串＝不显示） */
  line: string;
  position: PetPosition;
}

/** 桌宠主体尺寸（px），拖动边界按此尺寸钳制。 */
export const PET_SIZE = 64;

/** 各状态的短句库；抽取规则见 pickLine。 */
export const PET_LINES: Record<PetMood, string[]> = {
  idle: ['在窗边发了会儿呆', '随手翻了翻手边的书'],
  reading: ['这本书读到一半了', '安静看会儿书'],
  music: ['放了首喜欢的歌', '跟着节奏轻轻晃'],
  sleeping: ['蜷起来眯一会儿', '有点困，打个盹'],
  chatting: ['想和你说说话', '你终于来啦'],
};

export const DEFAULT_PET_PREFS: PetPrefs = {
  enabled: false,
  minimized: false,
  mood: 'idle',
  line: '',
  position: { x: 0, y: 0 },
};

function clamp(v: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, v));
}

/** 校验未知值是否为合法状态。 */
export function isPetMood(v: unknown): v is PetMood {
  return typeof v === 'string' && (PET_MOOD_ORDER as string[]).includes(v);
}

/** 状态机下一步：按顺序循环，非法当前值回到首项。 */
export function nextMood(current: PetMood): PetMood {
  const index = PET_MOOD_ORDER.indexOf(current);
  const safe = index < 0 ? 0 : index;
  return PET_MOOD_ORDER[(safe + 1) % PET_MOOD_ORDER.length];
}

/**
 * 按种子确定性抽一句状态短句。种子建议用 Date.now() / 点击计数；
 * 非法种子回落 0；空库返回空串。
 */
export function pickLine(mood: PetMood, seed: number): string {
  const lines = PET_LINES[mood] ?? PET_LINES.idle;
  if (lines.length === 0) return '';
  const s = Number.isFinite(seed) ? Math.floor(Math.abs(seed)) : 0;
  return lines[s % lines.length];
}

/**
 * 把拖动位置钳制在可视区域内：主体不超出宽高边界。
 * 宽高 <=0 时回落原点，避免 NaN 位置。
 */
export function clampPosition(
  x: number,
  y: number,
  size: number,
  width: number,
  height: number,
): PetPosition {
  const s = Number.isFinite(size) && size > 0 ? size : PET_SIZE;
  const maxX = Number.isFinite(width) && width > 0 ? Math.max(0, width - s) : 0;
  const maxY = Number.isFinite(height) && height > 0 ? Math.max(0, height - s) : 0;
  const nx = Number.isFinite(x) ? x : 0;
  const ny = Number.isFinite(y) ? y : 0;
  return { x: clamp(nx, 0, maxX), y: clamp(ny, 0, maxY) };
}

/** 归一化持久化偏好：缺省补默认、非法状态回落 idle、位置数字钳制。 */
export function normalizePetPrefs(raw: Partial<PetPrefs> | null | undefined): PetPrefs {
  const r = raw && typeof raw === 'object' ? raw : {};
  const mood = isPetMood(r.mood) ? r.mood : 'idle';
  const px = Number(r.position?.x);
  const py = Number(r.position?.y);
  const asBool = (v: unknown): boolean => v === true || v === 1;
  return {
    enabled: asBool(r.enabled),
    minimized: asBool(r.minimized),
    mood,
    line: typeof r.line === 'string' ? r.line : '',
    position: {
      x: Number.isFinite(px) ? px : 0,
      y: Number.isFinite(py) ? py : 0,
    },
  };
}
