/**
 * 底部 Tab 的唯一尺寸/材质定义（微信式：整条浅纸、顶部细线、无悬浮）。
 * 1.4.4 纸间皮肤：浅纸底取主题 tabbarBg；尺寸与结构不变；全 App 不提供深色主题。
 * 消息页进出会话时需要主动恢复，所以从路由文件里抽出来，避免循环依赖。
 */

import { StyleSheet } from 'react-native';

import type { Theme } from '../theme/tokens';

export function floatingTabBarStyle(theme: Theme, width: number) {
  return {
    backgroundColor: theme.tabbarBg,
    borderTopWidth: StyleSheet.hairlineWidth,
    borderTopColor: theme.hair,
    height: 58,
    paddingTop: 4,
    paddingBottom: 4,
    elevation: 0,
    shadowOpacity: 0,
  };
}
