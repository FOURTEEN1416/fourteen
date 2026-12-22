/**
 * Live2D-like 分层桌宠 · 纯逻辑（无 React / 无动画依赖，便于单测）。
 *
 * 覆盖：层序 / 状态映射、眨眼调度、二阶弹簧积分、视差与视线边界、
 * reduce-motion 静态降级判定。动画组件只负责把这里的结果落到 transform / opacity。
 *
 * 资产分层口径见 `assets/pets/layers/layer_ir.json`（由
 * `app/scripts/build_live2d_layers.py` 可重复生成）。
 */

import type { PetCharacter, PetState } from './petLogic';

// ── 层定义 ──────────────────────────────────────────────

export type LayerId =
  | 'back_hair'
  | 'body'
  | 'face'
  | 'eyes_open'
  | 'eyes_closed'
  | 'mouth'
  | 'mouth_open'
  | 'front_hair'
  | 'ornament';

/** 自底向上的绘制层序（与 layer_ir.json 一致）。 */
export const LAYER_ORDER: LayerId[] = [
  'back_hair',
  'body',
  'face',
  'eyes_open',
  'eyes_closed',
  'mouth',
  'mouth_open',
  'front_hair',
  'ornament',
];

/** 每状态从原图切出的层；eyes_closed / mouth_open 为 rig 覆盖层，跨状态复用。 */
export const STATE_LAYERS: LayerId[] = [
  'back_hair',
  'body',
  'face',
  'eyes_open',
  'mouth',
  'front_hair',
  'ornament',
];

// ── 状态动效开关（与 layer_ir.json stateFlags 对齐）────────

export interface MotionFlags {
  /** 是否允许眨眼（sleep / read / listen 锚点未对齐，不叠闭眼层） */
  blink: boolean;
  /** 呼吸浮动 */
  breath: boolean;
  /** 发丝 / 饰物弹簧摆动 */
  spring: boolean;
  /** 视线跟随 */
  gaze: boolean;
}

export const STATE_MOTION: Record<PetState, MotionFlags> = {
  idle: { blink: true, breath: true, spring: true, gaze: true },
  happy: { blink: true, breath: true, spring: true, gaze: true },
  sleep: { blink: false, breath: true, spring: false, gaze: false },
  read: { blink: false, breath: true, spring: true, gaze: true },
  listen: { blink: false, breath: true, spring: true, gaze: true },
};

// ── 眨眼调度 ──────────────────────────────────────────────

export const BLINK_DEFAULTS = {
  minIntervalMs: 2000,
  maxIntervalMs: 5000,
  closedMs: 120,
};

/** 归一化随机数注入点；测试可传固定值。 */
export type RandomFn = () => number;

/** 计算下一次眨眼起始时刻（ms 时间戳）。 */
export function nextBlinkAt(
  now: number,
  minIntervalMs: number = BLINK_DEFAULTS.minIntervalMs,
  maxIntervalMs: number = BLINK_DEFAULTS.maxIntervalMs,
  rand: RandomFn = Math.random,
): number {
  const min = Number.isFinite(minIntervalMs) && minIntervalMs >= 0 ? minIntervalMs : 0;
  const max = Number.isFinite(maxIntervalMs) && maxIntervalMs >= min ? maxIntervalMs : min;
  const jitter = min + rand() * (max - min);
  return (Number.isFinite(now) ? now : 0) + jitter;
}

/** 当前时刻是否处于闭眼区间。 */
export function isBlinking(now: number, blinkStart: number, closedMs: number = BLINK_DEFAULTS.closedMs): boolean {
  if (!Number.isFinite(now) || !Number.isFinite(blinkStart) || closedMs <= 0) return false;
  return now >= blinkStart && now < blinkStart + closedMs;
}

// ── 二阶弹簧（半隐式欧拉积分）─────────────────────────────

export interface SpringState {
  /** 当前位移 */
  x: number;
  /** 当前速度（单位 / 秒） */
  v: number;
}

export interface SpringParams {
  stiffness: number;
  damping: number;
  mass: number;
}

export const SPRING_DEFAULTS: SpringParams = { stiffness: 120, damping: 14, mass: 1 };

/**
 * 推进一步弹簧。返回新状态（不原地改）。
 * 加速度 a = (-k·(x-target) - c·v) / m；dt 取秒，非法 dt 回落 1/60。
 */
export function springStep(
  state: SpringState,
  target: number,
  params: Partial<SpringParams> = {},
  dtMs: number = 16.7,
): SpringState {
  const k =
    Number.isFinite(params.stiffness) && (params.stiffness as number) > 0
      ? (params.stiffness as number)
      : SPRING_DEFAULTS.stiffness;
  const c =
    Number.isFinite(params.damping) && (params.damping as number) >= 0
      ? (params.damping as number)
      : SPRING_DEFAULTS.damping;
  const m =
    Number.isFinite(params.mass) && (params.mass as number) > 0
      ? (params.mass as number)
      : SPRING_DEFAULTS.mass;
  const dt = Number.isFinite(dtMs) && dtMs > 0 ? dtMs / 1000 : 1 / 60;
  const tx = Number.isFinite(target) ? target : 0;
  const x = Number.isFinite(state.x) ? state.x : 0;
  const v = Number.isFinite(state.v) ? state.v : 0;
  const acc = (-k * (x - tx) - c * v) / m;
  const nv = v + acc * dt;
  const nx = x + nv * dt;
  return { x: Number.isFinite(nx) ? nx : 0, v: Number.isFinite(nv) ? nv : 0 };
}

// ── 视差 / 视线边界 ────────────────────────────────────────

/** 钳制到 [-1, 1]；非法输入回落 0。 */
export function clampUnit(v: number): number {
  if (!Number.isFinite(v)) return 0;
  return Math.max(-1, Math.min(1, v));
}

/**
 * 视线偏移：归一化触摸坐标 → 眼睛层小幅位移（px）。
 * 超出 [-1,1] 钳制；视线不超过 maxX / maxY。
 */
export function gazeOffset(
  lookX: number,
  lookY: number,
  maxX: number = 6,
  maxY: number = 3,
): { x: number; y: number } {
  const nx = clampUnit(lookX);
  const ny = clampUnit(lookY);
  return { x: nx * maxX, y: ny * maxY };
}

/**
 * 某一层的视差位移。depth 为层深系数：<0 背景反向，=1 本位，>1 前景放大。
 * max 为人物层最大视差（px）。
 */
export function layerParallax(
  nx: number,
  ny: number,
  depth: number,
  max: number = 10,
): { x: number; y: number } {
  const d = Number.isFinite(depth) ? depth : 1;
  const m = Number.isFinite(max) && max >= 0 ? max : 10;
  return { x: clampUnit(nx) * m * d, y: clampUnit(ny) * m * d };
}

// ── 可见性 / 静态降级 ─────────────────────────────────────

/**
 * 某层在当前状态 / 说话 / 眨眼下是否可见。
 * - eyes_open 与 eyes_closed 互斥；
 * - mouth_open 仅说话时叠在原始嘴层之上；
 * - ornament 缺素材时上层跳过（资产表给空即不可见）。
 */
export function layerVisible(
  layer: LayerId,
  state: PetState,
  speaking: boolean,
  blinking: boolean,
): boolean {
  const flags = STATE_MOTION[state] ?? STATE_MOTION.idle;
  switch (layer) {
    case 'eyes_open':
      return flags.blink ? !blinking : true;
    case 'eyes_closed':
      return flags.blink && blinking;
    case 'mouth_open':
      return speaking;
    default:
      return true;
  }
}

/** reduce-motion 或预览态是否整体静态（不挂循环 / 弹簧）。 */
export function shouldStatic(reduceMotion: boolean, preview: boolean): boolean {
  return Boolean(reduceMotion) || Boolean(preview);
}

/** 状态键合法性（与 petLogic.isPetState 对齐，这里不反向依赖）。 */
export function isLayerId(v: unknown): v is LayerId {
  return typeof v === 'string' && (LAYER_ORDER as string[]).includes(v);
}

// 角色 / 状态类型再导出，方便组件单层引用。
export type { PetCharacter, PetState };
