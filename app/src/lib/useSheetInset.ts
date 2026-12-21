/**
 * 底部弹层安全区 helper。
 *
 * 所有底部 Sheet / 面板统一叠 `useSafeAreaInsets().bottom`：在带 Home 指示条的
 * 机型上避免最后一行操作被系统手势条压住；无安全区时回落基础间距。
 * 遮罩统一走 `theme.overlay`，组件内不再写纯黑 0.35 或字面量。
 */

import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { space } from '../theme/tokens';

/** 弹层底部内边距：基础间距与安全区取大者。 */
export function useSheetBottomPad(): number {
  const insets = useSafeAreaInsets();
  return Math.max(space.lg, insets.bottom);
}
