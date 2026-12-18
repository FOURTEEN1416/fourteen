/**
 * 朋友圈 · 纸间皮肤（1.4.4 内页换皮，2026-12-16）。
 *
 * 结构与分布仍照微信朋友圈（封面 + 头像 + 昵称正文 + 赞评块 + 发表页），
 * 视觉改登录页同一套「纸间 Paper Atelier」：
 * 纸底 #F6F1E7、墨 #2D2B27、青石墨链接 #46606F、燕麦赞评块 #F3EEE4、发丝线 #E5DFD2；
 * 全 App 不提供深色主题，色板固定为浅色。
 */

import type { Theme } from '../../theme/tokens';

export interface MomentPalette {
  page: string;
  text: string;
  sub: string;
  link: string;
  block: string;
  divider: string;
  green: string;
  greenDisabled: string;
  inputBg: string;
  inputBorder: string;
  popupBg: string;
  popupText: string;
  icon: string;
  coverName: string;
  coverOverlay: string;
  meAvatarBg: string;
  meAvatarText: string;
  placeholder: string;
}

const LIGHT: MomentPalette = {
  page: '#F6F1E7',
  text: '#2D2B27',
  sub: '#6F6B63',
  link: '#46606F',
  block: '#F3EEE4',
  divider: '#E5DFD2',
  green: '#46606F',
  greenDisabled: 'rgba(70,96,111,0.38)',
  inputBg: '#F3EEE4',
  inputBorder: '#E5DFD2',
  popupBg: '#FFFDF9',
  popupText: '#2D2B27',
  icon: '#2D2B27',
  coverName: '#FFFFFF',
  coverOverlay: 'rgba(0,0,0,0.32)',
  meAvatarBg: '#DDE8ED',
  meAvatarText: '#46606F',
  placeholder: '#6F6B63',
};

export function momentPalette(_theme: Theme): MomentPalette {
  return LIGHT;
}

/** 可见范围枚举（后端 MomentBody 暂无字段，仅本机选择，不落服务器）。 */
export type MomentVisibility = 'public' | 'self';

export const VISIBILITY_OPTIONS: ReadonlyArray<{ value: MomentVisibility; label: string }> = [
  { value: 'public', label: '公开' },
  { value: 'self', label: '仅自己' },
];

/** 微信式时间：刚刚 / N分钟前 / N小时前 / 昨天 / M月D日 / YYYY年M月D日 */
export function wechatTime(ts: number, now: number = Date.now() / 1000): string {
  if (!ts || ts <= 0) return '';
  const diff = Math.max(0, Math.floor(now - ts));
  if (diff < 60) return '刚刚';
  if (diff < 3600) return `${Math.floor(diff / 60)}分钟前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}小时前`;
  const d = new Date(ts * 1000);
  const n = new Date(now * 1000);
  const dayStart = new Date(n.getFullYear(), n.getMonth(), n.getDate()).getTime() / 1000;
  if (ts >= dayStart - 86400) return '昨天';
  if (d.getFullYear() === n.getFullYear()) return `${d.getMonth() + 1}月${d.getDate()}日`;
  return `${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日`;
}
