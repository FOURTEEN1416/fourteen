import {
  BLINK_DEFAULTS,
  clampUnit,
  gazeOffset,
  isBlinking,
  isLayerId,
  layerParallax,
  layerVisible,
  LAYER_ORDER,
  nextBlinkAt,
  shouldStatic,
  springStep,
  STATE_MOTION,
  type LayerId,
} from '../src/features/pet/live2dLogic';

describe('live2d / 层序', () => {
  it('层序覆盖全部 9 层，状态层为其子集', () => {
    expect(LAYER_ORDER).toHaveLength(9);
    expect(LAYER_ORDER).toEqual([
      'back_hair',
      'body',
      'face',
      'eyes_open',
      'eyes_closed',
      'mouth',
      'mouth_open',
      'front_hair',
      'ornament',
    ]);
  });

  it('isLayerId 校验合法层', () => {
    expect(isLayerId('front_hair')).toBe(true);
    expect(isLayerId('nope')).toBe(false);
    expect(isLayerId(3)).toBe(false);
  });
});

describe('live2d / 状态动效开关', () => {
  it('idle / happy 可眨眼，sleep / read / listen 不叠闭眼层', () => {
    expect(STATE_MOTION.idle.blink).toBe(true);
    expect(STATE_MOTION.happy.blink).toBe(true);
    expect(STATE_MOTION.sleep.blink).toBe(false);
    expect(STATE_MOTION.read.blink).toBe(false);
    expect(STATE_MOTION.listen.blink).toBe(false);
  });

  it('sleep 关闭视线跟随与弹簧，其余保留呼吸', () => {
    expect(STATE_MOTION.sleep.gaze).toBe(false);
    expect(STATE_MOTION.sleep.spring).toBe(false);
    expect(STATE_MOTION.sleep.breath).toBe(true);
  });
});

describe('live2d / 眨眼调度', () => {
  it('nextBlinkAt 按随机区间落在 [now+min, now+max]', () => {
    expect(nextBlinkAt(1000, 2000, 5000, () => 0)).toBe(3000);
    expect(nextBlinkAt(1000, 2000, 5000, () => 1)).toBe(6000);
    const mid = nextBlinkAt(1000, 2000, 5000, () => 0.5);
    expect(mid).toBeGreaterThanOrEqual(3000);
    expect(mid).toBeLessThanOrEqual(6000);
  });

  it('非法时间戳回落基准，不抛错', () => {
    expect(nextBlinkAt(NaN)).toBeGreaterThanOrEqual(0);
  });

  it('isBlinking 仅在闭眼区间内为真', () => {
    const start = 1000;
    expect(isBlinking(1000, start, 120)).toBe(true);
    expect(isBlinking(1119, start, 120)).toBe(true);
    expect(isBlinking(1120, start, 120)).toBe(false);
    expect(isBlinking(900, start, 120)).toBe(false);
    expect(isBlinking(1000, NaN, 120)).toBe(false);
    expect(isBlinking(1000, start, 0)).toBe(false);
  });
});

describe('live2d / 二阶弹簧', () => {
  it('静止目标下位移保持有限且收敛', () => {
    let state = { x: 0, v: 0 };
    for (let i = 0; i < 200; i += 1) {
      state = springStep(state, 0, { stiffness: 120, damping: 14 }, 16.7);
    }
    expect(Number.isFinite(state.x)).toBe(true);
    expect(Math.abs(state.x)).toBeLessThan(1e-3);
    expect(Math.abs(state.v)).toBeLessThan(1e-3);
  });

  it('推到目标后产生回弹速度，不发散', () => {
    let state = { x: 10, v: 0 };
    for (let i = 0; i < 200; i += 1) {
      state = springStep(state, 0, { stiffness: 120, damping: 14 }, 16.7);
    }
    expect(Number.isFinite(state.x)).toBe(true);
    expect(Math.abs(state.x)).toBeLessThan(1e-3);
  });

  it('非法参数回落默认质量与步长', () => {
    const state = springStep({ x: NaN, v: NaN }, 5, { mass: 0, stiffness: NaN }, NaN);
    expect(Number.isFinite(state.x)).toBe(true);
    expect(Number.isFinite(state.v)).toBe(true);
  });
});

describe('live2d / 视差与视线', () => {
  it('clampUnit 钳制 [-1,1]，非法回落 0', () => {
    expect(clampUnit(0.4)).toBe(0.4);
    expect(clampUnit(2)).toBe(1);
    expect(clampUnit(-3)).toBe(-1);
    expect(clampUnit(NaN)).toBe(0);
  });

  it('gazeOffset 按视线上限缩放并钳制', () => {
    expect(gazeOffset(1, 1, 6, 3)).toEqual({ x: 6, y: 3 });
    expect(gazeOffset(-2, -2, 6, 3)).toEqual({ x: -6, y: -3 });
    expect(gazeOffset(0.5, -0.5)).toEqual({ x: 3, y: -1.5 });
  });

  it('layerParallax 按层深系数放大，负值反向', () => {
    const back = layerParallax(1, 0, -0.3, 10);
    const front = layerParallax(1, 0, 1.3, 10);
    expect(back.x).toBeCloseTo(-3);
    expect(front.x).toBeCloseTo(13);
    const bad = layerParallax(NaN, 0, NaN, 10);
    expect(bad.x).toBe(0);
  });
});

describe('live2d / 层可见性', () => {
  it('eyes_open 与 eyes_closed 互斥', () => {
    expect(layerVisible('eyes_open', 'idle', false, false)).toBe(true);
    expect(layerVisible('eyes_open', 'idle', false, true)).toBe(false);
    expect(layerVisible('eyes_closed', 'idle', false, false)).toBe(false);
    expect(layerVisible('eyes_closed', 'idle', false, true)).toBe(true);
  });

  it('不可眨眼状态始终显示 eyes_open，不叠闭眼层', () => {
    expect(layerVisible('eyes_open', 'sleep', false, true)).toBe(true);
    expect(layerVisible('eyes_closed', 'sleep', false, true)).toBe(false);
  });

  it('mouth_open 仅说话时可见', () => {
    expect(layerVisible('mouth_open', 'idle', true, false)).toBe(true);
    expect(layerVisible('mouth_open', 'idle', false, false)).toBe(false);
  });

  it('其余层默认可见', () => {
    expect(layerVisible('face', 'idle', false, false)).toBe(true);
    expect(layerVisible('front_hair', 'happy', true, true)).toBe(true);
  });
});

describe('live2d / 静态降级', () => {
  it('reduce-motion 或预览态判定静态', () => {
    expect(shouldStatic(true, false)).toBe(true);
    expect(shouldStatic(false, true)).toBe(true);
    expect(shouldStatic(false, false)).toBe(false);
  });

  it('眨眼默认区间常量可读', () => {
    expect(BLINK_DEFAULTS.minIntervalMs).toBeGreaterThan(0);
    expect(BLINK_DEFAULTS.maxIntervalMs).toBeGreaterThan(BLINK_DEFAULTS.minIntervalMs);
    expect(BLINK_DEFAULTS.closedMs).toBeGreaterThan(0);
  });
});

// 保持 LayerId 类型被引用，避免未使用告警。
export type { LayerId };
