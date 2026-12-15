/**
 * 会话列表时间格式化（消息页统一出口）。
 *
 * 规则（契约 §5 / 列表行时间）：
 *  - 当天：`HH:mm`（24 小时制，补零）
 *  - 昨天：`昨天`
 *  - 本周内（昨天之后 6 天内）：`星期一`…`星期日`
 *  - 更早：`YYYY/MM/DD`
 *
 * `ts` 为秒级时间戳；`now` 可选，默认取当前时间，便于测试。
 * 无有效时间戳时返回空串，不渲染「暂无」一类占位。
 */

const WEEKDAYS = ['星期日', '星期一', '星期二', '星期三', '星期四', '星期五', '星期六'];

function pad(n: number): string {
  return n < 10 ? `0${n}` : String(n);
}

function startOfDay(d: Date): Date {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate());
}

/** 两个日期相差的整天数（now - date，按本地日历日）。 */
function dayDiff(date: Date, now: Date): number {
  return Math.round((startOfDay(now).getTime() - startOfDay(date).getTime()) / 86_400_000);
}

export function formatChatTime(ts: number, now: number = Date.now()): string {
  if (!ts || ts <= 0) return '';

  const date = new Date(ts * 1000);
  if (Number.isNaN(date.getTime())) return '';

  const diff = dayDiff(date, new Date(now));

  if (diff <= 0) {
    return `${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }
  if (diff === 1) return '昨天';
  if (diff < 7) return WEEKDAYS[date.getDay()];

  return `${date.getFullYear()}/${pad(date.getMonth() + 1)}/${pad(date.getDate())}`;
}
