/**
 * 世界页展示辅助：时间、相对时长、需求与心情的人话标签。
 * 只做展示层换算，不触碰内部 id 与字段口径。
 */

/** 秒级 epoch → HH:mm */
export function clock(ts: number): string {
  const d = new Date(ts * 1000);
  const hh = String(d.getHours()).padStart(2, '0');
  const mm = String(d.getMinutes()).padStart(2, '0');
  return `${hh}:${mm}`;
}

/** 秒级 epoch → 相对时间：刚刚 / N 分钟前 / N 小时前 / N 天前 */
export function relative(ts: number, now: number = Date.now() / 1000): string {
  const diff = Math.max(0, Math.floor(now - ts));
  if (diff < 60) return '刚刚';
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
  return `${Math.floor(diff / 86400)} 天前`;
}

/** ISO 日期（YYYY-MM-DD）→ 中文短日期 */
export function dayLabel(day: string): string {
  const parts = day.split('-');
  if (parts.length !== 3) return day;
  const m = Number(parts[1]);
  const d = Number(parts[2]);
  if (!m || !d) return day;
  return `${m}月${d}日`;
}

/** 分钟数 → 人话时长 */
export function minutesLabel(min: number): string {
  const safe = Math.max(0, Math.round(min));
  if (safe < 60) return `${safe} 分钟`;
  const h = Math.floor(safe / 60);
  const m = safe % 60;
  return m ? `${h} 小时 ${m} 分钟` : `${h} 小时`;
}

/** 需求键 → 中文标签（顺序即四格展示顺序） */
export const NEED_LABEL: ReadonlyArray<{ key: string; label: string }> = [
  { key: 'rest', label: '休息' },
  { key: 'social', label: '社交' },
  { key: 'eat', label: '吃饭' },
  { key: 'solitude', label: '独处' },
];

/** 地点 id → 中文名（与后端 world/places.py 的 PLACE_CATALOG 同口径） */
const PLACE_LABEL: Record<string, string> = {
  home: '出租屋',
  work: '公司',
  street: '街上',
  shop: '便利店',
  cafe: '咖啡馆',
  transit: '路上',
};

export function placeLabel(loc: string): string {
  const key = String(loc || '').trim();
  if (!key) return '出租屋';
  return PLACE_LABEL[key] ?? key;
}

/** 心情数值 → 语气颜色：正向偏品牌绿，负向偏警示红，中间取灰 */
export function moodColor(value: number, brand: string, danger: string, dim: string): string {
  if (value >= 20) return brand;
  if (value > -20) return dim;
  return danger;
}
