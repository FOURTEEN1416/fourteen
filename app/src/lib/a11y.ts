/**
 * 无障碍 helper：读屏标签 / 角色 / 状态合并，与系统动态字体 / 减少动效。
 *
 * - `a11yButton(label)`：按钮的 accessibilityLabel + accessibilityRole 组合；
 * - `extractA11yLabel(children)`：从组件 children 递归提取可读文本，作为兜底读屏标签；
 * - `mergeA11yState(base, override)`：读屏状态合并，调用方显式值优先、默认值补齐；
 * - `useDynamicFontScale()`：订阅系统字号变化，App.tsx 注入全局 fontScale 时与用户设置字号相乘；
 * - `useSystemReduceMotion()`：订阅系统「减少动态效果」，与应用内 reduce_motion 合并；
 * - 所有读取在不可用环境回落 1 / false，不抛异常。
 */

import { useEffect, useState, type ReactNode } from 'react';
import {
  AccessibilityInfo,
  PixelRatio,
  type AccessibilityRole,
  type AccessibilityState,
} from 'react-native';

/** 标题级文本大字号上限（避免固定高行 / 标题裁切）。 */
export const FONT_SCALE_TITLE = 1.35;
/** 正文 / 按钮 / 行内文字大字号上限。 */
export const FONT_SCALE_BODY = 1.5;
/** 说明性长文本大字号上限。 */
export const FONT_SCALE_LONG_TEXT = 1.8;

/**
 * 读屏状态合并：`base` 为组件默认值，`override` 为调用方显式传入。
 * 调用方显式值优先；未传的字段沿用 base；不覆盖调用方显式 `false`。
 */
export function mergeA11yState(
  base?: AccessibilityState,
  override?: AccessibilityState,
): AccessibilityState {
  const out: AccessibilityState = { ...(base ?? {}) };
  if (!override) return out;
  if (override.disabled !== undefined) out.disabled = override.disabled;
  if (override.selected !== undefined) out.selected = override.selected;
  if (override.checked !== undefined) out.checked = override.checked;
  if (override.busy !== undefined) out.busy = override.busy;
  if (override.expanded !== undefined) out.expanded = override.expanded;
  return out;
}

/** 纯装饰符号（标点 / 几何符号 / 分隔符）：单独成文本时不进读屏标签。 */
const DECORATIVE_ONLY = /^[\s\p{P}\p{S}·•●○◦★☆◌_-]+$/u;

/**
 * 从 children 递归提取可读文本作为兜底读屏标签。
 * - 嵌套数组 / 元素逐级下钻到文本节点；
 * - 数字转字符串；空 / 布尔 / 纯装饰符号返回空串；
 * - 多层文本用单个空格拼接，避免标签粘连。
 */
export function extractA11yLabel(children: ReactNode): string {
  if (children == null || typeof children === 'boolean') return '';
  if (typeof children === 'string' || typeof children === 'number') {
    const text = String(children).trim();
    return DECORATIVE_ONLY.test(text) ? '' : text;
  }
  if (Array.isArray(children)) {
    return children
      .map(extractA11yLabel)
      .filter(Boolean)
      .join(' ')
      .trim();
  }
  if (typeof children === 'object' && 'props' in children) {
    const props = (children as { props: { children?: ReactNode } }).props;
    return extractA11yLabel(props?.children);
  }
  return '';
}

/** 按钮无障碍属性组合。 */
export function a11yButton(label: string, role: AccessibilityRole = 'button') {
  return {
    accessibilityLabel: label,
    accessibilityRole: role,
  };
}

/** 仅读屏标签（图标按钮 / 可点图片）。 */
export function a11yLabel(label: string) {
  return { accessibilityLabel: label };
}

/** 读屏补充说明（操作后果、手势提示）。 */
export function a11yHint(hint: string) {
  return { accessibilityHint: hint };
}

/** 读取系统字体缩放比（无系统设置时返回 1）。 */
export function systemFontScale(): number {
  try {
    const scale = PixelRatio.getFontScale();
    return typeof scale === 'number' && scale > 0 ? scale : 1;
  } catch {
    return 1;
  }
}

/** Hook 形式：组件挂载时取系统缩放比；RN 无稳定的字号变更事件，重新挂载 / 进入页面时刷新。 */
export function useDynamicFontScale(): number {
  const [scale, setScale] = useState<number>(() => systemFontScale());

  useEffect(() => {
    let alive = true;
    try {
      setScale(systemFontScale());
    } catch {
      if (alive) setScale(1);
    }
    return () => {
      alive = false;
    };
  }, []);

  return scale;
}

/**
 * 系统级「减少动态效果」开关。
 * 应用内 reduce_motion 与系统开关取 OR：任一开启都降级静态动画。
 * 订阅 `reduceMotionChanged` 事件并在卸载时清理，系统开关变化时即时刷新。
 */
export function useSystemReduceMotion(): boolean {
  const [enabled, setEnabled] = useState(false);

  useEffect(() => {
    let alive = true;
    try {
      AccessibilityInfo.isReduceMotionEnabled()
        .then((v) => {
          if (alive) setEnabled(Boolean(v));
        })
        .catch(() => undefined);
      const sub = AccessibilityInfo.addEventListener('reduceMotionChanged', (v) => {
        if (alive) setEnabled(Boolean(v));
      });
      return () => {
        alive = false;
        sub?.remove?.();
      };
    } catch {
      return undefined;
    }
  }, []);

  return enabled;
}
