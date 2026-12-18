/**
 * 无障碍 helper（P2-8）：读屏标签 / 角色 / 提示，与系统动态字体缩放。
 *
 * - `a11yButton(label)`：按钮的 accessibilityLabel + accessibilityRole 组合；
 * - `useDynamicFontScale()`：真实读取 `PixelRatio.getFontScale()`，
 *   App.tsx 注入全局 fontScale 时与用户设置字号相乘；
 * - 所有读取在不可用环境回落 1，不抛异常。
 */

import { PixelRatio, type AccessibilityRole } from 'react-native';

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

/** Hook 形式：组件挂载 / 系统字号变化时取最新缩放比。 */
export function useDynamicFontScale(): number {
  return systemFontScale();
}
