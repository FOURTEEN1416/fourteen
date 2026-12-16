/**
 * tokens.ts —— 设计系统唯一色值 / 尺寸来源（纸白 daylight · 夜间 ink · 浅纸 paper）。
 *
 * 【铁律】这是全 App 唯一色值来源，组件不得硬编码 #RRGGBB / rgba()；
 * 颜色、字号、行高、圆角、行高、间距、阴影一律从本文件导出。
 *
 * 用色边界（契约 §1）：
 *  - accent（青石墨 #46606F，暗色/纸感主题为铜色）只给动作 / 选态 / 发送键；
 *  - her（陶土 #8A4F39）只给「她」的存在感：名字、引用条、未读印章，不用于主按钮；
 *  - 正文对比度 ≥ 4.5:1；可点区域 ≥ 44。
 */

import { Platform, StyleSheet, TextStyle } from 'react-native';

export type ThemeName = 'daylight' | 'ink' | 'paper';

export interface Theme {
  // ---- 契约 §1 冻结字段（新） ----
  name: ThemeName;
  bg: string;
  surface: string;
  surface2: string;
  text: string;
  text2: string;
  text3: string;
  line: string;
  accent: string;
  her: string;
  danger: string;
  overlay: string;
  chatBgTint: string;

  // ---- 兼容旧字段（现有屏仍在使用 / 暂未迁移，一个都不删，只做取值对齐） ----
  bgTop: string;
  bgBottom: string;
  surfaceAlt: string;
  surfaceRaised: string;
  surfaceGlass: string;
  textDim: string;
  brand: string;
  brandSoft: string;
  accentSoft: string;
  bubbleMe: string;
  bubbleMeAlt: string;
  /** 1.4.5 气泡描边（柔和透明暖墨 / 青石墨线） */
  bubbleMeBorder: string;
  /** 1.4.5 气泡尾巴实体色（与半透气泡混合后的等效色，尾三角与气泡无缝） */
  bubbleMeSolid: string;
  bubbleMeText: string;
  bubbleThem: string;
  bubbleThemBorder: string;
  bubbleThemSolid: string;
  bubbleThemText: string;
  hair: string;
  borderStrong: string;
  success: string;
  warning: string;
  shadow: string;
  glowA: string;
  glowB: string;
}

export const themes: Record<ThemeName, Theme> = {
  daylight: {
    name: 'daylight',
    // 1.4.4 纸间微信（Paper Atelier × 微信结构）：结构/分布照搬微信，视觉换登录页同一套纸间皮肤。
    // 纸 #FAF7F1 / 纸面 #FFFDF9 / 发丝线 #E5DFD2 / 墨 #2D2B27 / 青石墨 #46606F+#DDE8ED / 陶土 #8A4F39。
    bg: '#F4EFE4',
    surface: '#FFFDF9',
    surface2: '#F3EEE4',
    text: '#2D2B27',
    text2: '#5C584F',
    text3: '#6F6B63',
    line: '#E5DFD2',
    accent: '#46606F',
    her: '#8A4F39',
    danger: '#8A4F39',
    overlay: 'rgba(45,43,39,0.42)',
    chatBgTint: '#F6F1E7',
    // 兼容旧字段
    bgTop: '#F6F1E7',
    bgBottom: '#F1ECE3',
    surfaceAlt: '#F3EEE4',
    surfaceRaised: '#FFFDF9',
    surfaceGlass: 'rgba(255,253,249,0.88)',
    textDim: '#6F6B63',
    brand: '#46606F',
    brandSoft: '#DDE8ED',
    accentSoft: '#DDE8ED',
    bubbleMe: 'rgba(221,232,237,0.86)',
    bubbleMeAlt: '#D3E1E8',
    bubbleMeBorder: 'rgba(70,96,111,0.22)',
    bubbleMeSolid: '#E0E9EC',
    bubbleMeText: '#2D2B27',
    bubbleThem: 'rgba(255,253,249,0.86)',
    bubbleThemBorder: 'rgba(45,43,39,0.13)',
    bubbleThemSolid: '#FDFBF6',
    bubbleThemText: '#2D2B27',
    hair: '#E5DFD2',
    borderStrong: '#8C867A',
    success: '#5F6E4C',
    warning: '#7A5F2C',
    shadow: 'rgba(45,43,39,0.14)',
    glowA: 'rgba(255,255,255,0)',
    glowB: 'rgba(255,255,255,0)',
  },
  ink: {
    name: 'ink',
    // 契约 §1：夜间
    bg: '#0E0F11',
    surface: '#17181B',
    surface2: '#1F2126',
    text: '#F2EDE4',
    text2: '#A8A29A',
    text3: '#7C7871',
    line: '#26282D',
    accent: '#C98457',
    her: '#C98457',
    danger: '#E06A6A',
    overlay: 'rgba(0,0,0,0.58)',
    chatBgTint: 'rgba(255,255,255,0.03)',
    // 兼容旧字段
    bgTop: '#121316',
    bgBottom: '#0B0C0E',
    surfaceAlt: '#1F2126',
    surfaceRaised: '#24262B',
    surfaceGlass: 'rgba(23,24,27,0.84)',
    textDim: '#A8A29A',
    brand: '#C98457',
    brandSoft: 'rgba(63,174,114,0.16)',
    accentSoft: 'rgba(63,174,114,0.16)',
    bubbleMe: '#2C5143',
    bubbleMeAlt: '#224137',
    bubbleMeBorder: '#224137',
    bubbleMeSolid: '#2C5143',
    bubbleMeText: '#F4FAF5',
    bubbleThem: '#1B2025',
    bubbleThemBorder: '#26282D',
    bubbleThemSolid: '#1B2025',
    bubbleThemText: '#F0ECE5',
    hair: '#26282D',
    borderStrong: 'rgba(255,255,255,0.18)',
    success: '#7BC49A',
    warning: '#E0A45E',
    shadow: 'rgba(0,0,0,0.50)',
    glowA: 'rgba(201,132,87,0.20)',
    glowB: 'rgba(63,174,114,0.16)',
  },
  paper: {
    name: 'paper',
    // daylight 的暖米色浅变体
    bg: '#F4EEE1',
    surface: '#FBF7EC',
    surface2: '#EDE4D2',
    text: '#1B1A16',
    text2: '#6E6658',
    text3: '#9A8F7C',
    line: '#E3D8C4',
    accent: '#B4703F',
    her: '#B4703F',
    danger: '#D14343',
    overlay: 'rgba(40,30,18,0.30)',
    chatBgTint: 'rgba(180,112,63,0.06)',
    // 兼容旧字段
    bgTop: '#F7F1E4',
    bgBottom: '#EBDFCB',
    surfaceAlt: '#EDE4D2',
    surfaceRaised: '#FFFDF7',
    surfaceGlass: 'rgba(251,247,236,0.86)',
    textDim: '#6E6658',
    brand: '#B4703F',
    brandSoft: 'rgba(180,112,63,0.14)',
    accentSoft: 'rgba(180,112,63,0.14)',
    bubbleMe: '#CBD9B8',
    bubbleMeAlt: '#BACDA5',
    bubbleMeBorder: '#BACDA5',
    bubbleMeSolid: '#CBD9B8',
    bubbleMeText: '#1C2B1B',
    bubbleThem: '#FFFDF7',
    bubbleThemBorder: '#E3D8C4',
    bubbleThemSolid: '#FFFDF7',
    bubbleThemText: '#1B1A16',
    hair: '#E3D8C4',
    borderStrong: 'rgba(90,70,40,0.22)',
    success: '#3F6E50',
    warning: '#95602F',
    shadow: 'rgba(70,52,30,0.16)',
    glowA: 'rgba(180,112,63,0.16)',
    glowB: 'rgba(53,94,72,0.12)',
  },
};

// ---- 间距刻度：2 / 4 / 6 / 8 / 10 / 12 / 14 / 16 / 20 / 24 / 28 / 32 / 40 ----
export const space = {
  xxs: 2,
  xs: 4,
  sm: 8,
  md: 12,
  lg: 16,
  xl: 20,
  xxl: 28,
  huge: 40,
  // 细分刻度（补齐半档）
  sm2: 6,
  md2: 10,
  lg2: 14,
  xl2: 24,
  xxl2: 32,
} as const;

// ---- 圆角（契约 §1）：卡片只保留两种语义——列表行（list 0，无卡片）、内容卡（card 12，有边界）----
// 气泡 8、输入 8；旧键 sm/md/lg/xl 保留兼容。
export const radius = {
  list: 0,
  card: 12,
  bubble: 8,
  bubbleTail: 8,
  input: 8,
  button: 8,
  avatar: 6,
  pill: 999,
  // 兼容旧键
  sm: 4,
  md: 6,
  lg: 8,
  xl: 12,
} as const;

// ---- 描边（hairline）：统一细边线宽度，避免散落 0.5 / 1px ----
export const hairline = {
  width: StyleSheet.hairlineWidth,
} as const;

// ---- 纸感层：纸纹透明度 / 硫酸纸衬 / 墨笔短条 ----
// 去硬边界不等于删纸感层：硫酸纸衬、纸纹、墨笔条保留，以毛边 / 羽化呈现。
export const paper = {
  /** 纸纹渐变叠层透明度 */
  textureOpacity: 0.05,
  /** 硫酸纸衬（错位半透明后层）透明度 */
  vellumOpacity: 0.72,
  /** 墨笔短条（铜色圆头）尺寸 */
  inkBar: { width: 40, height: 3, radius: 999 },
} as const;

// ---- 纸间扉页（登录页专用色板 · 与主题无关） ----
// 取值对齐《工程制图学习系统 · 纸间（Paper Atelier）设计系统》（design/2026-11-27-frontend-redesign/04-设计系统.md）：
// 纸面 #FAF7F1 / 墨 #2D2B27 / 青石墨 #46606F + #DDE8ED / 陶土 #8A4F39·#B06A4F / 印章 #EFE1D8；
// 角色命名而非色阶命名；深色只用于文字与 1–2px 细线，不做深色实心块、胶囊与投影塑料感。
export const cover = {
  paper: '#FAF7F1',
  paperBase: '#FFFDF9',
  card: '#FFFFFF',
  oat: '#F3EEE4',
  hairline: '#E5DFD2',
  ink: '#2D2B27',
  ink2: '#4A463F',
  pencil: '#5C584F',
  graphite: '#6F6B63',
  lineDraft: '#6E7A85',
  lineStrong: '#8C867A',
  rule: 'rgba(122,110,88,0.32)',
  ruleSoft: 'rgba(122,110,88,0.18)',
  indigoInk: '#46606F',
  indigoFill: '#DDE8ED',
  indigoFillHover: '#D3E1E8',
  clay: '#B06A4F',
  clayInk: '#8A4F39',
  clayFill: '#F2E3DA',
  stampInk: '#8A4F39',
  stampFill: '#EFE1D8',
  mossInk: '#5F6E4C',
  mossFill: '#E9EDDF',
  vellum: 'rgba(255,253,249,0.72)',
  vellumLift: 'rgba(255,253,249,0.88)',
  /** 1.4.5 聊天「消皱」罩：压淡纸纹对比度，让气泡 / 文字 / 输入条与纸面衔接更柔和 */
  paperWash: 'rgba(250,247,241,0.44)',
  /** 1.4.5 顶栏 / 输入条半透明纸带 */
  barVellum: 'rgba(252,249,244,0.82)',
  /** 1.4.5 聊天时间纸签底 */
  timeChip: 'rgba(255,253,249,0.66)',
  vellumEdge: 'rgba(45,43,39,0.10)',
  vellumEdgeBottom: 'rgba(45,43,39,0.16)',
  vellumHi: 'rgba(255,255,255,0.65)',
  tape: 'rgba(233,237,223,0.85)',
  tapeEdge: 'rgba(95,110,76,0.18)',
  arc: 'rgba(110,122,133,0.16)',
  shadow: 'rgba(45,43,39,0.16)',
  overlay: 'rgba(45,43,39,0.42)',
  white: '#FFFFFF',
} as const;

// ---- 行高（契约 §1） ----
export const rowH = {
  nav: 44,
  conversation: 72,
  contact: 60,
  setting: 52,
  tabbar: 64,
  composer: 56,
  bubbleAvatar: 40,
} as const;

// 兼容旧导出：会话 / 联系人行高
export const listRowHeight = {
  conversation: rowH.conversation,
  contact: rowH.contact,
} as const;

// ---- 动效 / 触控（契约 §1） ----
export const motion = {
  fast: 140,
  base: 220,
  slow: 320,
  easing: 'ease-out',
  enterOffsetY: 8,
} as const;

export const touch = { min: 44 } as const;

const sans = Platform.select({
  ios: 'PingFang SC',
  android: 'sans-serif',
  default: '"PingFang SC", "Microsoft YaHei", "Noto Sans SC", sans-serif',
});
const mono = Platform.select({ ios: 'Menlo', android: 'monospace', default: 'Menlo, monospace' });

/**
 * 纸间宋体标题字体栈（页面标题 / 会话名 / 聊天标题 / 我的昵称）。
 * 系统衬线：iOS Songti SC · Android serif（落到系统 NotoSerifCJK）· Web 走宋体栈。
 * 只用于标题级文字（≥17px），正文保持黑体（设计系统：宋体标题、黑体 UI）。
 */
export const serifFamily = Platform.select({
  ios: 'Songti SC',
  android: 'serif',
  default: '"Noto Serif SC", "Source Han Serif SC", "Songti SC", SimSun, serif',
}) as string;

export interface TypeScale {
  // 字号层级：顶层标题 title 22/30 · 聊天内导航 nav 17/22 · 正文 body 16/23 · 聊天 chat 16/23 · 元信息 meta 12.5 · badge 11
  nav: TextStyle;
  title: TextStyle;
  body: TextStyle;
  chat: TextStyle;
  meta: TextStyle;
  badge: TextStyle;
  h1: TextStyle;
  // 兼容旧键
  display: TextStyle;
  eyebrow: TextStyle;
  number: TextStyle;
  mono: TextStyle;
}

/** 字号与行高同比乘 scale；meta 12.5 等小数原样保留。 */
export function typeScale(scale: number): TypeScale {
  const f = (n: number) => n * scale;
  return {
    nav: {
      fontFamily: sans,
      fontSize: f(17),
      lineHeight: f(22),
      fontWeight: '600',
      letterSpacing: 0,
    },
    title: {
      fontFamily: sans,
      fontSize: f(22),
      lineHeight: f(30),
      fontWeight: '600',
      letterSpacing: 0,
    },
    body: { fontFamily: sans, fontSize: f(16), lineHeight: f(23), fontWeight: '400' },
    chat: { fontFamily: sans, fontSize: f(16), lineHeight: f(23), fontWeight: '400' },
    meta: { fontFamily: sans, fontSize: f(12.5), lineHeight: f(18), letterSpacing: 0 },
    badge: { fontFamily: sans, fontSize: f(11), lineHeight: f(15), fontWeight: '500' },
    h1: {
      fontFamily: sans,
      fontSize: f(28),
      lineHeight: f(36),
      fontWeight: '600',
      letterSpacing: 0,
    },
    // 兼容旧键
    display: {
      fontFamily: sans,
      fontSize: f(28),
      lineHeight: f(36),
      fontWeight: '700',
      letterSpacing: 0,
    },
    eyebrow: {
      fontFamily: sans,
      fontSize: f(12),
      lineHeight: f(16),
      fontWeight: '500',
      letterSpacing: 0.3,
    },
    number: { fontFamily: sans, fontSize: f(26), lineHeight: f(32), fontWeight: '600' },
    mono: { fontFamily: mono, fontSize: f(12), lineHeight: f(16) },
  };
}

// ---- 阴影：list / card / pressed 三档；夜间整体降低透明度 ----
export type ShadowKind = 'list' | 'card' | 'pressed';

export interface ShadowToken {
  shadowColor: string;
  shadowOpacity: number;
  shadowRadius: number;
  shadowOffset: { width: number; height: number };
  elevation: number;
}

export function shadow(kind: ShadowKind, dark = false): ShadowToken {
  if (dark) {
    switch (kind) {
      case 'list':
        return { shadowColor: '#000000', shadowOpacity: 0.18, shadowRadius: 4, shadowOffset: { width: 0, height: 1 }, elevation: 1 };
      case 'pressed':
        return { shadowColor: '#000000', shadowOpacity: 0.22, shadowRadius: 6, shadowOffset: { width: 0, height: 2 }, elevation: 3 };
      case 'card':
      default:
        return { shadowColor: '#000000', shadowOpacity: 0.28, shadowRadius: 12, shadowOffset: { width: 0, height: 4 }, elevation: 5 };
    }
  }
  switch (kind) {
    case 'list':
      return { shadowColor: '#171614', shadowOpacity: 0.05, shadowRadius: 4, shadowOffset: { width: 0, height: 1 }, elevation: 1 };
    case 'pressed':
      return { shadowColor: '#171614', shadowOpacity: 0.08, shadowRadius: 6, shadowOffset: { width: 0, height: 2 }, elevation: 3 };
    case 'card':
    default:
      return { shadowColor: '#171614', shadowOpacity: 0.12, shadowRadius: 12, shadowOffset: { width: 0, height: 4 }, elevation: 5 };
  }
}

/** 角色稳定色：群聊 / 头像底色按 character_id 哈希，不随帧变动；暖铜 / 墨灰系，不做灰块感。 */
const AVATAR_COLORS = ['#B4703F', '#8A6A4E', '#6B7A72', '#7C6B5E', '#9A7B5A', '#5E6E66'];

export function avatarColor(id: string): string {
  let h = 0;
  for (let i = 0; i < id.length; i += 1) h = (h * 31 + id.charCodeAt(i)) % 9973;
  return AVATAR_COLORS[h % AVATAR_COLORS.length];
}
