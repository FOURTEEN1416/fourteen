/**
 * 消息页下拉托盘阈值判定测试（纯函数，不触网）。
 * 指南 §4.1：下拉 ≥64dp 展开；负偏移达标才触发，正偏移 / 未达标不展开。
 */

import { revealTrayForOffset, TRAY_THRESHOLD_DP } from '../src/features/messages/tray';

describe('revealTrayForOffset', () => {
  it('阈值为 64dp', () => {
    expect(TRAY_THRESHOLD_DP).toBe(64);
  });

  it('负偏移达到阈值展开托盘', () => {
    expect(revealTrayForOffset(-64)).toBe(true);
    expect(revealTrayForOffset(-120)).toBe(true);
  });

  it('未达到阈值 / 正偏移不展开', () => {
    expect(revealTrayForOffset(-30)).toBe(false);
    expect(revealTrayForOffset(0)).toBe(false);
    expect(revealTrayForOffset(12)).toBe(false);
  });

  it('非有限偏移返回 false，不抛错', () => {
    expect(revealTrayForOffset(Number.NaN)).toBe(false);
  });
});
