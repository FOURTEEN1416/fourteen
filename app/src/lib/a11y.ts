/**
 * 无障碍 helper：读屏标签 / 角色 / 提示，与系统动态字体 / 减少动效。
 *
 * - `a11yButton(label)`：按钮的 accessibilityLabel + accessibilityRole 组合；
 * - `useDynamicFontScale()`：订阅系统字号变化，App.tsx 注入全局 fontScale 时与用户设置字号相乘；
 * - `useSystemReduceMotion()`：订阅系统「减少动态效果」，与应用内 reduce_motion 合并；
 * - 所有读取在不可用环境回落 1 / false，不抛异常。
 */

import { useEffect, useState } from 'react';
import { AccessibilityInfo, PixelRatio, type AccessibilityRole } from 'react-native';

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
      const sub = AccessibilityInfo.addEventListener('reduceMotionChanged', (v) =>
        setEnabled(Boolean(v)),
      );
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
