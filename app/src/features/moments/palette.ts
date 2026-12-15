/**
 * 朋友圈 · 微信视觉口径（2026-12-15「尽可能还原微信」）。
 *
 * 这一屏不走暖纸主题色，而是按微信朋友圈的经典配色走：
 * 白底、#191919 正文、#576B95 昵称/地点/点赞名单、#F7F7F7 赞评块、
 * #07C160 发表/发送；墨色夜间主题切换为深色对应值。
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
  page: '#FFFFFF',
  text: '#191919',
  sub: '#B2B2B2',
  link: '#576B95',
  block: '#F7F7F7',
  divider: '#EDEDED',
  green: '#07C160',
  greenDisabled: 'rgba(7,193,96,0.42)',
  inputBg: '#F7F7F7',
  inputBorder: '#E5E5E5',
  popupBg: 'rgba(76,76,76,0.96)',
  popupText: '#FFFFFF',
  icon: '#191919',
  coverName: '#FFFFFF',
  coverOverlay: 'rgba(0,0,0,0.32)',
  meAvatarBg: '#E8ECF2',
  meAvatarText: '#576B95',
  placeholder: '#B2B2B2',
};

const DARK: MomentPalette = {
  page: '#111214',
  text: '#E8E6E1',
  sub: '#7C7871',
  link: '#7D90B8',
  block: '#1E2024',
  divider: '#26282D',
  green: '#07C160',
  greenDisabled: 'rgba(7,193,96,0.35)',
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
