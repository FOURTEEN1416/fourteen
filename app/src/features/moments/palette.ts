/**
 * 朋友圈 · 纸间皮肤（1.4.4 内页换皮，2026-12-16；2026-12-21 并入主题 token）。
 *
 * 结构与分布照微信朋友圈（封面 + 头像 + 昵称正文 + 赞评块 + 发表页）；
 * 色值全部从 `theme.*` 语义 token 映射，随 daylight / paper 主题走，不再保留
 * 与主题平行的本地 LIGHT 色板。封面图上的白字与图片罩属图片例外，单独保留。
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

/** 把主题 token 映射到朋友圈视图所需的语义槽位；daylight 取值与旧 LIGHT 对齐。 */
export function momentPalette(theme: Theme): MomentPalette {
  return {
    page: theme.chatBgTint,
    text: theme.text,
    sub: theme.text3,
    link: theme.accent,
    block: theme.surface2,
    divider: theme.line,
    green: theme.accent,
    greenDisabled: theme.text3,
    inputBg: theme.surface2,
    inputBorder: theme.line,
    popupBg: theme.surface,
    popupText: theme.text,
    icon: theme.text,
    // 封面图上的昵称白字：压在照片上的反白文字，不随纸面主题翻转。
    coverName: '#FFFFFF',
    // 封面图压暗罩：图片可读性例外，保持低透黑罩。
    coverOverlay: 'rgba(0,0,0,0.32)',
    meAvatarBg: theme.brandSoft,
    meAvatarText: theme.brand,
    placeholder: theme.text3,
  };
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
