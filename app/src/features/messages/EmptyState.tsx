/**
 * 会话空态：轻提示 + 2~3 个可直接发送的 chip。
 * 不再用整屏大图 Hero；小信息卡走 usePortrait（presence 槽位），纸感层保留。
 */

import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { InfoCardPortrait } from '../../components/InfoCard';
import { usePortrait } from '../../lib/portrait';
import { useTheme } from '../../theme/ThemeProvider';
import { cover, radius, space, touch } from '../../theme/tokens';

interface EmptyStateProps {
  cid: string;
  name: string;
  status?: string;
  prompts: string[];
  onPick: (text: string) => void;
}

export function EmptyState({ cid, name, status, prompts, onPick }: EmptyStateProps) {
  const { theme, type } = useTheme();
  const portrait = usePortrait(cid, 'presence', { name, status });

  return (
    <View style={styles.root}>
      <InfoCardPortrait portrait={portrait} size="presence" ratio="1:1" />
      <Text style={[type.meta, { color: theme.text2, marginTop: space.md, textAlign: 'center' }]}>
        {status || '她刚好也在想你'}
      </Text>
      <View style={styles.chipRow}>
        {prompts.map((text) => (
          <Pressable
            key={text}
            onPress={() => onPick(text)}
            accessibilityRole="button"
            accessibilityLabel={text}
            hitSlop={6}
            style={({ pressed }) => [
              styles.chip,
              {
                // 1.4.5 纸签半透硫酸纸底：透一点纸纹，不再像白色贴纸
                backgroundColor: theme.name === 'ink' ? theme.surface : cover.vellum,
                borderColor: theme.line,
                opacity: pressed ? 0.7 : 1,
                minHeight: touch.min,
              },
            ]}
          >
            <Text style={[type.body, { color: theme.text, fontSize: 13.5 }]}>{text}</Text>
          </Pressable>
        ))}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, alignItems: 'center', justifyContent: 'center', paddingHorizontal: space.xl, paddingBottom: space.huge },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', justifyContent: 'center', gap: 10, marginTop: space.lg },
  chip: {
    paddingHorizontal: 16,
    paddingVertical: 9,
    borderRadius: radius.sm,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
});
