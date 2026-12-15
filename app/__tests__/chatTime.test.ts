import { formatChatTime } from '../src/lib/chatTime';

/**
 * 固定时钟：2026-12-15（周二）12:00:00 本地时区。
 * 用本地 Date 构造，保证 week/天边界与被测函数一致。
 */
const NOW = new Date(2026, 11, 15, 12, 0, 0).getTime();
const sec = (y: number, m: number, d: number, h = 0, mi = 0): number =>
  Math.floor(new Date(y, m - 1, d, h, mi, 0).getTime() / 1000);

describe('formatChatTime', () => {
  it('无效时间戳返回空串', () => {
    expect(formatChatTime(0, NOW)).toBe('');
    expect(formatChatTime(-1, NOW)).toBe('');
    expect(formatChatTime(Number.NaN, NOW)).toBe('');
  });

  it('当天返回 HH:mm（24 小时制补零）', () => {
    expect(formatChatTime(sec(2026, 12, 15, 9, 5), NOW)).toBe('09:05');
    expect(formatChatTime(sec(2026, 12, 15, 23, 59), NOW)).toBe('23:59');
  });

  it('昨天返回「昨天」', () => {
    expect(formatChatTime(sec(2026, 12, 14, 20, 30), NOW)).toBe('昨天');
  });

  it('本周内（昨天之后 6 天）返回星期几', () => {
    // 2026-12-12 是星期六，距 now 3 天
    expect(formatChatTime(sec(2026, 12, 12, 18, 0), NOW)).toBe('星期六');
    // 2026-12-13 是星期日，距 now 2 天
    expect(formatChatTime(sec(2026, 12, 13, 8, 0), NOW)).toBe('星期日');
  });

  it('更早的日期返回 YYYY/MM/DD', () => {
    expect(formatChatTime(sec(2026, 12, 7, 10, 0), NOW)).toBe('2026/12/07');
    expect(formatChatTime(sec(2025, 1, 3, 10, 0), NOW)).toBe('2025/01/03');
  });

  it('未传 now 时使用当前时间（不抛错）', () => {
    const today = Math.floor(Date.now() / 1000);
    expect(formatChatTime(today)).toMatch(/^\d{2}:\d{2}$/);
  });
});
