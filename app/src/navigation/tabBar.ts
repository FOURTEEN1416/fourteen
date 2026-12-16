/**
 * 底部 Tab 的唯一尺寸/材质定义（微信式：整条浅纸、顶部细线、无悬浮）。
 * 1.4.4 纸间皮肤：浅纸底 #FAF7F1（墨色夜间回落 surface），尺寸与结构不变。
 * 消息页进出会话时需要主动恢复，所以从路由文件里抽出来，避免循环依赖。
 */

import { StyleSheet } from 'react-native';

import type { Theme } from '../theme/tokens';

export function floatingTabBarStyle(theme: Theme, width: number) {
  return {
    backgroundColor: theme.name === 'ink' ? theme.surface : '#FAF7F1',
    borderTopWidth: StyleSheet.hairlineWidth,
    borderTopColor: theme.hair,
    height: 58,
    paddingTop: 4,
    paddingBottom: 4,
    elevation: 0,
    shadowOpacity: 0,
  };
}
