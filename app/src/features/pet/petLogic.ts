/**
 * 桌宠 · 纯逻辑（无 React / 无动画依赖，便于单测）。
 *
 * 状态：待机 idle / 开心 happy / 睡觉 sleep / 看书 read / 倾听 listen；
 * 角色素材键：shisi / alan / xiaoman / generic。
 * 世界状态、亲密度 → 状态与台词的映射全部走这里，失败由调用方本地降级。
 */

export type PetState = 'idle' | 'happy' | 'sleep' | 'read' | 'listen';

export type PetCharacter = 'shisi' | 'alan' | 'xiaoman' | 'generic';

export const PET_STATE_ORDER: PetState[] = ['idle', 'happy', 'sleep', 'read', 'listen'];

export const PET_STATE_LABEL: Record<PetState, string> = {
  idle: '待机',
  happy: '开心',
  sleep: '睡觉',
  read: '看书',
  listen: '倾听',
};

export interface PetPosition {
  x: number;
  y: number;
}

export interface PetPrefs {
  /** 桌宠总开关（默认关，用户主动开启） */
  enabled: boolean;
  /** 收起为小立绘（不卸载，可展开） */
  minimized: boolean;
  state: PetState;
  /** 当前气泡短句（空串＝不显示） */
  line: string;
  position: PetPosition;
  /** 是否挂在系统桌面悬浮窗（仅 Android） */
  systemOverlay: boolean;
}

/** 桌宠主体显示宽（dp）；高按精灵画布比例 640/512。 */
export const PET_SIZE = 120;
export const PET_SPRITE_RATIO = 640 / 512;

/** 头顶气泡最大宽度（dp）；超出折行，最多三行。 */
export const PET_BUBBLE_MAX_WIDTH = 184;

export const DEFAULT_PET_PREFS: PetPrefs = {
  enabled: false,
  minimized: false,
  state: 'idle',
  line: '',
  position: { x: 0, y: 0 },
  systemOverlay: false,
};

/** 手势判定阈值（纯常量，便于单测）。 */
export const TAP_MOVE_PX = 8;
export const LONG_PRESS_MS = 500;
export const DOUBLE_TAP_MS = 300;

// ── 角色解析 ────────────────────────────────────────────

const ID_ALIAS: Record<string, PetCharacter> = {
  default: 'shisi',
  shisi: 'shisi',
  fourteen: 'shisi',
  alan: 'alan',
  xiaoman: 'xiaoman',
  generic: 'generic',
};

const NAME_ALIAS: Array<[RegExp, PetCharacter]> = [
  [/十四|shisi/i, 'shisi'],
  [/阿岚|alan/i, 'alan'],
  [/小满|xiaoman/i, 'xiaoman'],
  [/林挽夏|挽夏|generic/i, 'generic'],
];

/**
 * 角色 id / 显示名 → 素材键。
 * 读不到或未收录时回落 generic（默认形象），绝不抛错。
 */
export function resolveCharacterKey(
  characterId?: string | null,
  name?: string | null,
): PetCharacter {
  const id = (characterId ?? '').trim().toLowerCase();
  if (ID_ALIAS[id]) return ID_ALIAS[id];
  const nm = (name ?? '').trim();
  for (const [re, key] of NAME_ALIAS) {
    if (re.test(nm)) return key;
  }
  return 'generic';
}

/** 各角色当前可用状态；缺失状态由 resolveSpriteState 回落 idle。 */
const AVAILABLE_STATES: Record<PetCharacter, PetState[]> = {  shisi: ['idle', 'happy', 'sleep', 'read', 'listen'],
  alan: ['idle', 'happy', 'sleep', 'read', 'listen'],
  xiaoman: ['idle', 'happy', 'sleep', 'read', 'listen'],
  generic: ['idle', 'happy', 'sleep', 'read', 'listen'],
};

/** 状态素材解析：该角色缺素材时回落 idle。 */
export function resolveSpriteState(char: PetCharacter, state: PetState): PetState {
  return AVAILABLE_STATES[char].includes(state) ? state : 'idle';
}

// ── 台词池 ──────────────────────────────────────────────

/** 各状态基础短句；抽取规则见 pickLine。 */
export const PET_LINES: Record<PetState, string[]> = {
  idle: ['在窗边发了会儿呆', '随手翻了翻手边的书', '等着你的消息', '把桌面收拾了一下', '抬头看了看窗外'],
  happy: ['见到你真开心', '嘿嘿，被你摸头了', '今天心情不错', '尾巴都要摇起来了', '跟你待着就很舒服'],
  sleep: ['蜷起来眯一会儿', '有点困，打个盹', '嘘，她睡着了', '眼皮有点沉，歇会儿', '抱着胳膊闭目养神'],
  read: ['这本书读到一半了', '安静看会儿书', '陪我一起看书吧', '这一页写得挺有意思', '翻到新的一章了'],
  listen: ['我在认真听你说', '你说的我都记着', '靠近一点说吧', '把声音调小，听你讲', '你慢慢说，我听着'],
};

/** 亲密度高档位的亲昵短句；缺省回落基础池。 */
const AFFECTIONATE_LINES: Record<PetState, string[]> = {
  idle: ['有你在旁边就很安心', '今天也想见你', '你来了，我就不孤单了'],
  happy: ['最喜欢你啦', '一直在等你', '只想黏着你'],
  sleep: ['靠着你睡一会儿就好', '梦里也有你', '你守着我，我才睡得稳'],
  read: ['读给你听好不好', '我们一起慢慢看', '读到有趣的就讲给你'],
  listen: ['只听你一个人说', '你的心事我都接住', '你说什么我都信'],
};

/**
 * 按种子确定性抽一句状态台词。
 * affinityTier ≥2 走亲昵池；非法种子回落 0；空库返回空串。
 */
export function pickLine(
  state: PetState,
  seed: number,
  affinityTier = 1,
): string {
  const base = PET_LINES[state] ?? PET_LINES.idle;
  const pool = affinityTier >= 2 ? AFFECTIONATE_LINES[state] ?? base : base;
  if (pool.length === 0) return '';
  const s = Number.isFinite(seed) ? Math.floor(Math.abs(seed)) : 0;
  return pool[s % pool.length];
}

// ── 世界 / 亲密度 → 状态映射 ────────────────────────────

/** 世界快照可读字段；字段缺失一律按本地兜底，不伪造接口。 */
export interface WorldHint {
  mood?: number | null;
  energy?: number | null;
  action?: string | null;
  place?: string | null;
}

/**
 * 把世界快照映射到桌宠状态。
 * 动作 / 地点关键词优先；其次心情 ≥70 → happy，精力 ≤25 → sleep；兜底 idle。
 * 入参为 null/undefined 时直接 idle（本地降级路径）。
 */
export function selectStateFromWorld(hint: WorldHint | null | undefined): PetState {
  if (!hint) return 'idle';
  const text = `${hint.action ?? ''} ${hint.place ?? ''}`.toLowerCase();
  if (/sleep|nap|困|睡|打盹/.test(text)) return 'sleep';
  if (/read|book|study|书|读|学/.test(text)) return 'read';
  if (/listen|music|song|hear|听|歌|音乐/.test(text)) return 'listen';
  const mood = typeof hint.mood === 'number' && Number.isFinite(hint.mood) ? hint.mood : null;
  const energy = typeof hint.energy === 'number' && Number.isFinite(hint.energy) ? hint.energy : null;
  if (mood !== null && mood >= 70) return 'happy';
  if (energy !== null && energy <= 25) return 'sleep';
  return 'idle';
}

/**
 * 亲密度档位：1 初识 / 2 亲近 / 3 亲密。
 * stage 文案与相伴天数任一命中即可；读不到按 1 兜底。
 */
export function affinityTier(stage?: string | null, daysTogether?: number | null): number {
  const s = (stage ?? '').toLowerCase();
  if (/lover|恋人|亲密|深爱|stage.?3/.test(s)) return 3;
  if (/close|亲近|喜欢|stage.?2/.test(s)) return 2;
  const days = typeof daysTogether === 'number' && Number.isFinite(daysTogether) ? daysTogether : 0;
  if (days >= 30) return 2;
  return 1;
}

// ── 位置 / 归一化 ──────────────────────────────────────

function clamp(v: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, v));
}

/** 校验未知值是否为合法状态。 */
export function isPetState(v: unknown): v is PetState {
  return typeof v === 'string' && (PET_STATE_ORDER as string[]).includes(v);
}

/** 状态机下一步：按顺序循环，非法当前值回到首项。 */
export function nextState(current: PetState): PetState {
  const index = PET_STATE_ORDER.indexOf(current);
  const safe = index < 0 ? 0 : index;
  return PET_STATE_ORDER[(safe + 1) % PET_STATE_ORDER.length];
}

/**
 * 把拖动位置钳制在可视区域内：主体不超出宽高边界，顶部不低于 minTop。
 * 宽高 <=0 时回落安全区原点，避免 NaN 位置。
 */
export function clampPosition(
  x: number,
  y: number,
  size: number,
  width: number,
  height: number,
  minTop = 0,
): PetPosition {
  const s = Number.isFinite(size) && size > 0 ? size : PET_SIZE;
  const maxX = Number.isFinite(width) && width > 0 ? Math.max(0, width - s) : 0;
  const maxY = Number.isFinite(height) && height > 0 ? Math.max(minTop, height - s) : minTop;
  const nx = Number.isFinite(x) ? x : 0;
  const ny = Number.isFinite(y) ? y : minTop;
  return { x: clamp(nx, 0, maxX), y: clamp(ny, minTop, maxY) };
}

/** 全局 App 内悬浮桌宠主体显示宽（dp）；高按精灵画布比例 640/512。 */
export const PET_OVERLAY_SIZE = 80;

/** 底部 Tab 栏占位高度（dp）：悬浮窗纵向不得压到「我」与正文区。 */
export const TAB_BAR_HEIGHT = 60;

/** 悬浮窗位置钳制入参：屏幕 / 主体尺寸与安全区insets。 */
export interface OverlayBounds {
  x: number;
  y: number;
  width: number;
  height: number;
  petW: number;
  petH: number;
  insetsTop: number;
  insetsBottom: number;
  /** 底部常驻栏（Tab 栏）占位高度，悬浮窗下沿必须让出来 */
  bottomBar: number;
}

/**
 * 把悬浮窗位置钳在安全区内：
 *  - 横向留 8dp 半贴边手柄余量，不出左右屏边；
 *  - 纵向不低于顶部标题栏安全线，下沿不压 Tab 栏 / 手势条；
 *  - 宽高 / 主体尺寸非法时回落默认值，避免 NaN 落点。
 */
export function clampPetPosition(bounds: OverlayBounds): PetPosition {
  const w = Number.isFinite(bounds.width) && bounds.width > 0 ? bounds.width : 1;
  const h = Number.isFinite(bounds.height) && bounds.height > 0 ? bounds.height : 1;
  const petW = Number.isFinite(bounds.petW) && bounds.petW > 0 ? bounds.petW : PET_OVERLAY_SIZE;
  const petH = Number.isFinite(bounds.petH) && bounds.petH > 0 ? bounds.petH : petW * PET_SPRITE_RATIO;
  const insetsTop = Number.isFinite(bounds.insetsTop) ? bounds.insetsTop : 0;
  const insetsBottom = Number.isFinite(bounds.insetsBottom) ? bounds.insetsBottom : 0;
  const bottomBar = Number.isFinite(bounds.bottomBar) && bounds.bottomBar >= 0 ? bounds.bottomBar : TAB_BAR_HEIGHT;
  const topSafe = insetsTop + 52;
  const maxY = Math.max(topSafe, h - insetsBottom - bottomBar - petH - 12);
  const maxX = Math.max(8, w - petW - 8);
  const x = Number.isFinite(bounds.x) ? bounds.x : 8;
  const y = Number.isFinite(bounds.y) ? bounds.y : topSafe;
  return { x: clamp(x, 8, maxX), y: clamp(y, topSafe, maxY) };
}

/**
 * 悬浮窗默认落点：左缘中部偏下（屏高约 62% 处），避开右下正文与底栏；
 * 尺寸 / 安全区非法时由 clampPetPosition 回落安全区。
 */
export function defaultOverlayPosition(
  width: number,
  height: number,
  petW: number,
  petH: number,
  insetsTop: number,
  insetsBottom: number,
  bottomBar: number,
): PetPosition {
  const h = Number.isFinite(height) && height > 0 ? height : 1;
  return clampPetPosition({
    x: 8,
    y: h * 0.62,
    width,
    height,
    petW,
    petH,
    insetsTop,
    insetsBottom,
    bottomBar,
  });
}

/** 默认落点：右下角安全区（避开状态栏 / 顶部标题栏 / 底部手势条）。 */
export function defaultPosition(
  width: number,
  height: number,
  insetsTop: number,
  insetsBottom: number,
  size: number,
): PetPosition {
  const w = Number.isFinite(width) ? width : 0;
  const h = Number.isFinite(height) ? height : 0;
  const s = Number.isFinite(size) && size > 0 ? size : PET_SIZE;
  return {
    x: Math.max(8, w - s - 12),
    y: Math.max(insetsTop + 52, h - insetsBottom - s - 8),
  };
}

/** 旧位置迁移判定：原点或被旧版压在标题栏高度的位置，给默认落点。 */
export function isLegacyPosition(p: PetPosition, minTop: number): boolean {
  return (p.x === 0 && p.y === 0) || p.y < minTop;
}

/** 手势：位移是否在轻点范围内。 */
export function isTap(dx: number, dy: number): boolean {
  return Math.abs(dx) <= TAP_MOVE_PX && Math.abs(dy) <= TAP_MOVE_PX;
}

/** 手势：按住时长是否达到长按阈值。 */
export function isLongPress(durationMs: number): boolean {
  return Number.isFinite(durationMs) && durationMs >= LONG_PRESS_MS;
}

/** 归一化持久化偏好：缺省补默认、非法状态回落 idle、位置数字钳制、布尔严格归一。 */
export function normalizePetPrefs(raw: Partial<PetPrefs> | null | undefined): PetPrefs {
  const r = raw && typeof raw === 'object' ? raw : {};
  const legacy = r as { state?: unknown; mood?: unknown; system_overlay?: unknown };
  const rawState = legacy.state ?? legacy.mood;
  const state = isPetState(rawState) ? rawState : 'idle';
  const px = Number(r.position?.x);
  const py = Number(r.position?.y);
  const asBool = (v: unknown): boolean => v === true || v === 1;
  return {
    enabled: asBool(r.enabled),
    minimized: asBool(r.minimized),
    state,
    line: typeof r.line === 'string' ? r.line : '',
    position: {
      x: Number.isFinite(px) ? px : 0,
      y: Number.isFinite(py) ? py : 0,
    },
    systemOverlay: asBool(r.systemOverlay ?? legacy.system_overlay),
  };
}

// ── 待机小动作（纯调度，组件只负责落地 transform）─────────

/** 待机小动作：左右张望 / 歪头 / 轻跳 / 视线游移。 */
export type IdleAction = 'look-left' | 'look-right' | 'tilt' | 'hop' | 'wander';

/** 环境粒子数量（AmbientParticles 用）。 */
export const PET_PARTICLE_COUNT = 5;

const IDLE_ACTION_POOL: IdleAction[] = ['look-left', 'look-right', 'tilt', 'hop', 'wander'];

type RandomFn = () => number;

/** 随机下一次待机小动作的时刻（ms 时间戳）；区间 4–8s，非法 now 兜底 0。 */
export function nextIdleActionAt(now: number, rand: RandomFn = Math.random): number {
  const base = Number.isFinite(now) ? now : 0;
  const jitter = 4000 + rand() * 4000;
  return base + jitter;
}

/** 按种子确定性抽一个待机小动作；非法种子回落首项。 */
export function pickIdleAction(seed: number): IdleAction {
  const s = Number.isFinite(seed) ? Math.floor(Math.abs(seed)) : 0;
  return IDLE_ACTION_POOL[s % IDLE_ACTION_POOL.length];
}
