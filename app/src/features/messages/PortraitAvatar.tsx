/**
 * 消息域头像：一律走 usePortrait 管线（槽位 list-avatar），不直接引用真人脸素材。
 * 有无自定义图/场景图时渲染图片；否则渲染「纸感信息卡」占位（纸白底 + 发丝线 + 墨色末字）。
 */

import React from 'react';
import { Image, Text, View } from 'react-native';

import { usePortrait } from '../../lib/portrait';
import { useTheme } from '../../theme/ThemeProvider';
import { avatarColor, radius } from '../../theme/tokens';

export function PortraitAvatar({
  cid,
  name,
  size = 40,
}: {
  cid: string;
  name: string;
  size?: number;
}) {
  const { theme } = useTheme();
  const portrait = usePortrait(cid || 'me', 'list-avatar', { name });
  const source = portrait.uri ? { uri: portrait.uri } : portrait.source;
  const fallback = (name || cid || '我').trim().slice(-1) || '·';

  if (source) {
    return (
      <View
        style={{
          width: size,
          height: size,
          borderRadius: radius.avatar,
          overflow: 'hidden',
          backgroundColor: theme.surface2,
        }}
      >
        <Image source={source} style={{ width: size, height: size }} resizeMode="cover" />
      </View>
    );
  }

  return (
    <View
      style={{
        width: size,
        height: size,
        borderRadius: radius.avatar,
        backgroundColor: theme.surface2,
        borderWidth: 0.5,
        borderColor: theme.line,
        alignItems: 'center',
        justifyContent: 'center',
      }}
    >
      <Text
        style={{
          color: avatarColor(cid || 'me'),
          fontSize: size * 0.38,
          fontWeight: '500',
        }}
      >
        {fallback}
      </Text>
    </View>
  );
}