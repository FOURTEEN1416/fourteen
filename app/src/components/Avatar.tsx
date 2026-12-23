/**
 * 头像组件（1.3.0 起不再引用真人脸素材）：统一走 `usePortrait` 管线（槽位 list-avatar）。
 *
 * 解析顺序：自定义上传图 → 场景图（仅 `kind:'scene'` 且带 photoKey）→ 信息卡占位。
 * 占位是「纸感信息卡」：纸白底 + 发丝线 + 角色专属墨色首字，不出现真人照片也不出现灰块。
 *
 * `online` 右下角在线点；`ring` 加 1.5px 暖铜外环（用于「她」）。
 * 取色一律走主题 token，本文件不写死角色色值。
 */

import React from 'react';
import { Image, Text, View, type ViewStyle } from 'react-native';

import { usePortrait } from '../lib/portrait';
import { useTheme } from '../theme/ThemeProvider';
import { avatarColor, radius } from '../theme/tokens';

export interface AvatarProps {
  /** 角色 id（别名 `default` 解析到 `shisi`） */
  id: string;
  /** 显示名；信息卡占位取末字做墨色字 */
  name?: string;
  /** 边长，默认 44 */
  size?: number;
  /** 取哪一类素材，默认 `list-avatar` */
  slot?: 'list-avatar' | 'presence' | 'chat-hero' | 'cast-hero' | 'moment-cover';
  /** 右下角在线绿点 */
  online?: boolean;
  /** 1.5px 暖铜外环（用于「她」） */
  ring?: boolean;
  /** 圆角，默认 6（tokens.radius.avatar） */
  radius?: number;
}

export function Avatar({
  id,
  name,
  size = 44,
  slot = 'list-avatar',
  online = false,
  ring = false,
  radius: corner,
}: AvatarProps) {
  const { theme } = useTheme();
  const portrait = usePortrait(id, slot, name ? { name } : {});
  const source = portrait.uri ? { uri: portrait.uri } : portrait.source;
  const r = corner ?? radius.avatar;
  const label = (name ?? id ?? '').trim().slice(-1) || '·';

  const tileStyle: ViewStyle = {
    width: size,
    height: size,
    borderRadius: r,
    overflow: 'hidden',
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: theme.surface2,
    borderWidth: ring ? 1.5 : 0.5,
    borderColor: ring ? theme.her : theme.line,
  };

  const a11yLabel = (name ?? id ?? '').trim();

  return (
    <View
      style={{ width: size, height: size }}
      accessible
      accessibilityRole="image"
      accessibilityLabel={a11yLabel}
    >
      <View style={tileStyle}>
        {source ? (
          <Image source={source} style={{ width: size, height: size }} resizeMode="cover" />
        ) : (
          <Text
            style={{
              color: avatarColor(id),
              fontSize: size * 0.38,
              fontWeight: '500',
              fontFamily: undefined,
            }}
          >
            {label}
          </Text>
        )}
      </View>
      {online ? (
        <View
          style={{
            position: 'absolute',
            right: 0,
            bottom: 0,
            width: 10,
            height: 10,
            borderRadius: 5,
            backgroundColor: theme.success,
            borderWidth: 2,
            borderColor: theme.bg,
          }}
        />
      ) : null}
    </View>
  );
}