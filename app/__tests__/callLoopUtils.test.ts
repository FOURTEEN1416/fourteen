/**
 * 通话循环纯函数测试（VAD 判定 / 计时格式化 / 段序归一化）。
 * 不触网、不依赖原生模块。
 */

import {
  formatClock,
  meteringIsVoice,
  normalizeSegments,
  vadStep,
  type VadState,
} from '../src/features/messages/callLoopUtils';

describe('meteringIsVoice', () => {
  it('人声电平（约 -22dB）判为有声，环境电平（-38dB 以下）判为无声', () => {
    expect(meteringIsVoice(-22)).toBe(true);
    expect(meteringIsVoice(-36)).toBe(false);
    expect(meteringIsVoice(-40)).toBe(false);
  });

  it('缺失 / 非数值按无声处理', () => {
    expect(meteringIsVoice(undefined)).toBe(false);
    expect(meteringIsVoice(null)).toBe(false);
    expect(meteringIsVoice(Number.NaN)).toBe(false);
  });
});

describe('vadStep 决策', () => {
  it('说过话且有声够长、静音持续够久 → stop', () => {
    const state: VadState = { startedAt: 0, speakingMs: 400, silentMs: 700, hasSpoken: true };
    const { decision } = vadStep(state, -40, 1000, 120);
    expect(decision).toBe('stop');
  });

  it('一直无声达到重置时长 → reset', () => {
    const state: VadState = { startedAt: 0, speakingMs: 0, silentMs: 0, hasSpoken: false };
    const { decision } = vadStep(state, -40, 12_000, 120);
    expect(decision).toBe('reset');
  });

  it('录音达到上限 → stop（即使仍在说话）', () => {
    const state: VadState = { startedAt: 0, speakingMs: 1000, silentMs: 100, hasSpoken: true };
    const { decision } = vadStep(state, -20, 15_000, 120);
    expect(decision).toBe('stop');
  });

  it('开场不久、尚未成句 → continue', () => {
    const state: VadState = { startedAt: 0, speakingMs: 120, silentMs: 120, hasSpoken: true };
    const { decision } = vadStep(state, -40, 1000, 120);
    expect(decision).toBe('continue');
  });

  it('累积状态随有声 / 静音推进', () => {
    const first = vadStep(
      { startedAt: 0, speakingMs: 0, silentMs: 0, hasSpoken: false, noiseFloorDb: -45 },
      -20,
      120,
      120,
    );
    expect(first.state.speakingMs).toBe(120);
    expect(first.state.hasSpoken).toBe(true);
    const second = vadStep(first.state, -40, 240, 120);
    expect(second.state.silentMs).toBe(120);
  });

  it('首帧 -160dB 无效电平不参与底噪，嘈杂环境（-10~-16dB）常驻底噪不误判，只有更响的人声才触发', () => {
    let s: VadState = { startedAt: 0, speakingMs: 0, silentMs: 0, hasSpoken: false, noiseFloorDb: null };
    // 录音器刚启动的无效值
    s = vadStep(s, -160, 120, 120).state;
    expect(s.noiseFloorDb).toBeNull();
    expect(s.hasSpoken).toBe(false);
    // MuMu 实测底噪 -10 ~ -16
    s = vadStep(s, -10.7, 240, 120).state;
    s = vadStep(s, -13.2, 360, 120).state;
    s = vadStep(s, -15.5, 480, 120).state;
    expect(s.hasSpoken).toBe(false);
    // 人声 -3dB 超过动态阈值（约 -9 ~ -8）
    s = vadStep(s, -3.0, 600, 120).state;
    s = vadStep(s, -3.0, 720, 120).state;
    s = vadStep(s, -3.0, 840, 120).state;
    expect(s.hasSpoken).toBe(true);
    expect(s.speakingMs).toBe(360);
    // 回到底噪后持续 700ms → stop
    let decision = 'continue';
    for (let t = 960; t <= 1680; t += 120) {
      const r = vadStep(s, -13, t, 120);
      s = r.state;
      decision = r.decision;
    }
    expect(decision).toBe('stop');
  });

  it('开场即人声（-5dB）也能触发，不会被首帧底噪吞掉', () => {
    const r = vadStep(
      { startedAt: 0, speakingMs: 0, silentMs: 0, hasSpoken: false, noiseFloorDb: null },
      -5,
      120,
      120,
    );
    expect(r.state.hasSpoken).toBe(true);
  });

  it('恒定高底噪（-30dB）不误判人声，突然变响（-10dB）才判有声并可成句', () => {
    let s: VadState = { startedAt: 0, speakingMs: 0, silentMs: 0, hasSpoken: false, noiseFloorDb: null };
    s = vadStep(s, -30, 120, 120).state;
    expect(s.noiseFloorDb).toBe(-30);
    expect(s.hasSpoken).toBe(false);
    // 连续底噪：不应判成说话，12s 后重置
    s = vadStep(s, -30, 12_000, 120).state;
    expect(s.hasSpoken).toBe(false);
    // 说话开始
    s = vadStep(s, -10, 12_120, 120).state;
    expect(s.hasSpoken).toBe(true);
    expect(s.speakingMs).toBe(120);
    s = vadStep(s, -10, 12_240, 120).state;
    s = vadStep(s, -10, 12_360, 120).state;
    expect(s.speakingMs).toBe(360);
    // 回到 -30 底噪，持续 700ms → stop
    let decision = 'continue';
    for (let t = 12_480; t <= 13_200; t += 120) {
      const r = vadStep(s, -30, t, 120);
      s = r.state;
      decision = r.decision;
    }
    expect(decision).toBe('stop');
  });
});

describe('formatClock', () => {
  it('0 毫秒 → 00:00', () => {
    expect(formatClock(0)).toBe('00:00');
  });
  it('分秒补零', () => {
    expect(formatClock(65_000)).toBe('01:05');
    expect(formatClock(125_000)).toBe('02:05');
  });
  it('负数兜底为 00:00', () => {
    expect(formatClock(-1000)).toBe('00:00');
  });
});

describe('normalizeSegments', () => {
  it('按段序号升序排列', () => {
    const out = normalizeSegments([{ index: 2 }, { index: 0 }, { index: 1 }]);
    expect(out.map((s) => s.index)).toEqual([0, 1, 2]);
  });
});
