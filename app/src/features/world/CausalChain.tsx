/**
 * 世界·此刻因果链：刚刚 → 因此 → 接下来，竖线 + 圆点串成的时间轴样式。
 * 只渲染有文案的段落；空段落不占位。数据只读自 WorldNow.cause / next。
 */

import React from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { Card } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

interface Props {
  just: string;
  therefore: string;
  next?: string;
}

export default function CausalChain({ just, therefore, next }: Props) {
  const { theme, type } = useTheme();

  const steps = [
    { label: '刚刚', text: just },
    { label: '因此', text: therefore },
    { label: '接下来', text: next ?? '' },
  ].filter((step) => step.text.trim().length > 0);

  if (steps.length === 0) return null;

  return (
    <Card style={styles.card}>
      {steps.map((step, index) => {
        const last = index === steps.length - 1;
        return (
          <View key={step.label} style={styles.step}>
            <View style={styles.rail}>
              <View
                style={[
                  styles.dot,
                  { backgroundColor: last ? theme.brand : theme.textDim },
                ]}
              />
              {last ? null : <View style={[styles.railLine, { backgroundColor: theme.hair }]} />}
            </View>
            <View style={styles.body}>
              <Text style={[type.meta, { color: theme.textDim }]}>{step.label}</Text>
              <Text style={[type.body, { color: theme.text, marginTop: 2 }]}>{step.text}</Text>
            </View>
          </View>
        );
      })}
    </Card>
  );
}

const styles = StyleSheet.create({
  card: {
    gap: 0,
    borderRadius: 0,
    borderWidth: 0,
    borderTopWidth: StyleSheet.hairlineWidth,
    borderBottomWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 16,
    paddingVertical: 12,
  },
  step: { flexDirection: 'row', gap: space.md },
  rail: { width: 22, alignItems: 'center' },
  dot: { width: 10, height: 10, borderRadius: radius.pill, marginTop: 6 },
  railLine: { width: 1.5, flex: 1, marginTop: 4, marginBottom: space.sm },
  body: { flex: 1, paddingBottom: space.md },
});
