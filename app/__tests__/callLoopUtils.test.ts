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
    const first = vadStep({ startedAt: 0, speakingMs: 0, silentMs: 0, hasSpoken: false }, -20, 120, 120);
    expect(first.state.speakingMs).toBe(120);
    expect(first.state.hasSpoken).toBe(true);
    const second = vadStep(first.state, -40, 240, 120);
    expect(second.state.silentMs).toBe(120);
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
