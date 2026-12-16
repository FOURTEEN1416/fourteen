/**
 * 朋友圈 · 纸间皮肤（1.4.4 内页换皮，2026-12-16）。
 *
 * 结构与分布仍照微信朋友圈（封面 + 头像 + 昵称正文 + 赞评块 + 发表页），
 * 视觉改登录页同一套「纸间 Paper Atelier」：
 * 纸底 #F6F1E7、墨 #2D2B27、青石墨链接 #46606F、燕麦赞评块 #F3EEE4、发丝线 #E5DFD2；
 * 墨色夜间主题切换为深色对应值。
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
  popupBg: 'rgba(45,43,39,0.94)',
  popupText: '#FFFDF9',
  icon: '#2D2B27',
  coverName: '#FFFFFF',
  coverOverlay: 'rgba(0,0,0,0.32)',
  meAvatarBg: '#DDE8ED',
  meAvatarText: '#46606F',
  placeholder: '#6F6B63',
};

const DARK: MomentPalette = {
  page: '#111214',
  text: '#E8E6E1',
  sub: '#7C7871',
  link: '#7D90B8',
  block: '#1E2024',
  divider: '#26282D',
  green: '#C98457',
  greenDisabled: 'rgba(201,132,87,0.38)',
  inputBg: '#1E2024',
  inputBorder: '#2C2F35',
  popupBg: 'rgba(58,61,66,0.97)',
  popupText: '#FFFFFF',
  icon: '#E8E6E1',
  coverName: '#FFFFFF',
  coverOverlay: 'rgba(0,0,0,0.42)',
  meAvatarBg: '#2A2E36',
  meAvatarText: '#7D90B8',
  placeholder: '#6B6660',
};

export function momentPalette(theme: Theme): MomentPalette {
  return theme.name === 'ink' ? DARK : LIGHT;
}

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
