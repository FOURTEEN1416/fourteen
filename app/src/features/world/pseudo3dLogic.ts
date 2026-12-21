/**
 * 伪 3D 立绘卡 · 纯逻辑（无 React / 无动画依赖，便于单测）。
 *
 * 分层视差与倾斜全部由归一化位移推导：
 *  - 拖动相对卡心的偏移按组件尺寸归一到 [-1, 1]；
 *  - 倾斜角（deg）与视差位移（px）由归一值乘上限，钳制在范围内；
 *  - 背景层反向小位移、人物层本位、前景光晕层放大位移，形成 2D 伪 3D 层次。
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
};

/** 钳制到 [-1, 1]；非法输入回落 0。 */
export function clampUnit(v: number): number {
  if (!Number.isFinite(v)) return 0;
  return Math.max(-1, Math.min(1, v));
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
