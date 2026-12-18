/**
 * 引路人头像：中性身份徽标，纸感渐变底 + 指南针图标，不用角色本人头像。
 * 「引路人」名字由气泡组件渲染在头像上方。
 */

import React from 'react';
import { StyleSheet, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { LinearGradient } from 'expo-linear-gradient';

import { useTheme } from '../../theme/ThemeProvider';
import { radius } from '../../theme/tokens';

export const GUIDE_NAME = '引路人';

export function GuideBadge({ size = 40 }: { size?: number }) {
  const { theme } = useTheme();
  return (
    <View style={{ width: size, height: size }}>
      <LinearGradient
        colors={[theme.accentSoft, theme.surface]}
        start={{ x: 0, y: 0 }}
        end={{ x: 1, y: 1 }}
        style={[
          styles.badge,
          { borderColor: theme.line, borderRadius: radius.avatar, width: size, height: size },
        ]}
      >
        <Ionicons name="compass-outline" size={size * 0.5} color={theme.accent} />
      </LinearGradient>
    </View>
  );
}

const styles = StyleSheet.create({
  badge: {
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: StyleSheet.hairlineWidth,
  },
});
