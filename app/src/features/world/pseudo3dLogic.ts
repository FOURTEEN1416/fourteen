/**
 * 伪 3D 立绘卡 · 纯逻辑（无 React / 无动画依赖，便于单测）。
 *
 * 分层视差与倾斜全部由归一化位移推导：
 *  - 拖动相对卡心的偏移按组件尺寸归一到 [-1, 1]；
 *  - 倾斜角（deg）与视差位移（px）由归一值乘上限，钳制在范围内；
 *  - 背景层反向小位移、人物层本位、前景光晕层放大位移，形成 2D 伪 3D 层次。
 *
 * 另含大屏仪表盘所需的纯换算：情绪比例、sparkline 点位、环形刻度、时段归类。
 */

export interface Tilt {
  /** 绕 X 轴倾斜角（deg，上抬为正） */
  rx: number;
  /** 绕 Y 轴倾斜角（deg，右倾为正） */
  ry: number;
  /** 人物层水平视差（px） */
  px: number;
  /** 人物层垂直视差（px） */
  py: number;
}

export interface Pseudo3DOptions {
  /** 最大倾斜角（deg），默认 10 */
  maxTilt: number;
  /** 最大视差位移（px），默认 10 */
  parallax: number;
}

export const PSEUDO3D_DEFAULTS = {
  maxTilt: 10,
  parallax: 10,
  /** 呼吸浮动周期（ms） */
  breathDuration: 3200,
  /** 空闲自动微摆幅度（deg） */
  idleTilt: 3.5,
};

/** 钳制到 [-1, 1]；非法输入回落 0。 */
export function clampUnit(v: number): number {
  if (!Number.isFinite(v)) return 0;
  return Math.max(-1, Math.min(1, v));
}

/** 钳制到 [0, 1]；非法输入回落 0。 */
export function clamp01(v: number): number {
  if (!Number.isFinite(v)) return 0;
  return Math.max(0, Math.min(1, v));
}

/**
 * 由拖动位移计算倾斜与视差。
 *
 * @param dx 相对卡心的水平位移（px）
 * @param dy 相对卡心的垂直位移（px）
 * @param size 卡体短边（px），用于归一化；<=0 回落 1
 */
export function normalizeTilt(
  dx: number,
  dy: number,
  size: number,
  options: Partial<Pseudo3DOptions> = {},
): Tilt {
  const opts = { ...PSEUDO3D_DEFAULTS, ...options };
  const base = Number.isFinite(size) && size > 0 ? size : 1;
  const nx = clampUnit(dx / (base / 2));
  const ny = clampUnit(dy / (base / 2));
  // `|| 0` 把 -0 归一成 0，避免深比较 / 动画值出现负零
  return {
    // 手指往哪边拖，卡片像被带过去：垂直拖动对应绕 X 轴，符号取反
    rx: -ny * opts.maxTilt || 0,
    ry: nx * opts.maxTilt || 0,
    px: nx * opts.parallax || 0,
    py: ny * opts.parallax || 0,
  };
}

/**
 * 某一层的视差位移。depth 为层深系数：
 *  - <0 背景反向（如 -0.3）；=1 人物本位；>1 前景放大（如 1.3）。
 */
export function layerParallax(tilt: Tilt, depth: number): { x: number; y: number } {
  const d = Number.isFinite(depth) ? depth : 1;
  return { x: tilt.px * d, y: tilt.py * d };
}

/** 角色名兜底首字：去空白取首字符；空名回落占位字。 */
export function initialChar(name: string | undefined | null): string {
  const trimmed = (name ?? '').trim();
  return trimmed ? trimmed.slice(0, 1) : '她';
}

/** 心情数值（-100..100）→ 0..1 比例；非法回落 0.5（中性）。 */
export function moodRatio(value: number): number {
  if (!Number.isFinite(value)) return 0.5;
  return clamp01((value + 100) / 200);
}

/** sparkline 点位：值映射到容器内 0..1 坐标；空输入返回空数组。 */
export function sparklinePoints(
  values: number[],
  min = -100,
  max = 100,
): Array<{ x: number; y: number }> {
  const safeMin = Number.isFinite(min) ? min : -100;
  const safeMax = Number.isFinite(max) ? max : 100;
  const span = safeMax > safeMin ? safeMax - safeMin : 1;
  const pts = values
    .filter((v) => Number.isFinite(v))
    .map((v) => Math.max(safeMin, Math.min(safeMax, v)));
  if (pts.length === 0) return [];
  return pts.map((v, i) => ({
    x: pts.length === 1 ? 0.5 : i / (pts.length - 1),
    y: 1 - (v - safeMin) / span,
  }));
}

export interface DonutSegment {
  key: string;
  /** 起始角（deg） */
  start: number;
  /** 扫掠角（deg） */
  sweep: number;
  /** 是否已填充 */
  filled: boolean;
}

/** 环形刻度：count 格，前 filled 格点亮；起始角默认 -90（正上方）。 */
export function donutSegments(count: number, filled: number, startDeg = -90): DonutSegment[] {
  const total = Math.max(0, Math.floor(count));
  if (total === 0) return [];
  const safeFilled = Math.max(0, Math.min(total, Math.floor(filled)));
  const sweep = 360 / total;
  return Array.from({ length: total }, (_, i) => ({
    key: `seg-${i}`,
    start: startDeg + i * sweep,
    sweep,
    filled: i < safeFilled,
  }));
}

/** 舞台伪 3D 倾斜上限：绕 X 轴 ±10°、绕 Y 轴 ±16°、Z 轴轻倾 ±3°。 */
export const STAGE_TILT_DEFAULTS = {
  maxRotateX: 10,
  maxRotateY: 16,
  maxRotateZ: 3,
  parallax: 10,
} as const;

export interface StageTilt {
  /** 绕 X 轴倾斜角（deg，上抬为正） */
  rx: number;
  /** 绕 Y 轴倾斜角（deg，右倾为正） */
  ry: number;
  /** 绕 Z 轴轻倾角（deg） */
  rz: number;
  /** 人物层水平视差（px） */
  px: number;
  /** 人物层垂直视差（px） */
  py: number;
}

/**
 * 舞台伪 3D 倾斜：由相对卡心的位移归一化到 [-1,1]，
 * X / Y 轴用各自上限，Z 轴取较小的轻倾；视差位移乘 parallax。
 * 非法尺寸回落 1，非法位移回落 0，不抛错。
 */
export function stageTilt(
  dx: number,
  dy: number,
  size: number,
  options: Partial<typeof STAGE_TILT_DEFAULTS> = {},
): StageTilt {
  const opts = { ...STAGE_TILT_DEFAULTS, ...options };
  const base = Number.isFinite(size) && size > 0 ? size : 1;
  const nx = clampUnit(dx / (base / 2));
  const ny = clampUnit(dy / (base / 2));
  return {
    rx: -ny * opts.maxRotateX || 0,
    ry: nx * opts.maxRotateY || 0,
    rz: nx * opts.maxRotateZ || 0,
    px: nx * opts.parallax || 0,
    py: ny * opts.parallax || 0,
  };
}

/** 一天时段：早 <11 / 午 11–14 / 晚 14–18 / 夜 其余。 */
export type Daypart = 'morning' | 'noon' | 'evening' | 'night';

export function daypartOf(ts: number): Daypart {
  const d = new Date(ts * 1000);
  const h = d.getHours();
  if (h < 11) return 'morning';
  if (h < 14) return 'noon';
  if (h < 18) return 'evening';
  return 'night';
}
