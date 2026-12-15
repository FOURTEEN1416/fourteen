/**
 * 说话波形：几根竖条错落脉冲，纯 Animated 实现，不引依赖。
 * 用于通话页「她正在说话」与流内状态提示。
 */

import React, { useEffect, useRef } from 'react';
import { Animated, StyleSheet, Text, View } from 'react-native';

import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

const BAR_COUNT = 5;
const BAR_HEIGHT = 18;
const BAR_WIDTH = 4;

export function Waveform({ label, tone }: { label?: string; tone?: 'brand' | 'dim' }) {
  const { theme, type } = useTheme();
  const bars = useRef<Animated.Value[]>(
    Array.from({ length: BAR_COUNT }, () => new Animated.Value(0.35)),
  );

  useEffect(() => {
    const loops = bars.current.map((value, index) =>
      Animated.loop(
        Animated.sequence([
          Animated.timing(value, {
            toValue: 1,
            duration: 340,
            delay: index * 70,
            useNativeDriver: true,
          }),
          Animated.timing(value, { toValue: 0.35, duration: 340, useNativeDriver: true }),
        ]),
      ),
    );
    loops.forEach((loop) => loop.start());
    return () => loops.forEach((loop) => loop.stop());
  }, []);

  const barColor = tone === 'dim' ? theme.textDim : theme.brand;

  return (
    <View style={styles.wrap}>
      <View style={styles.bars}>
        {bars.current.map((value, index) => (
          <Animated.View
            key={index}
            style={[
              styles.bar,
              { backgroundColor: barColor, transform: [{ scaleY: value }] },
            ]}
          />
        ))}
      </View>
      {label ? (
        <Text style={[type.meta, { color: theme.textDim, marginLeft: space.sm }]}>{label}</Text>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { flexDirection: 'row', alignItems: 'center', paddingVertical: space.sm },
  bars: { flexDirection: 'row', alignItems: 'center', gap: 3, height: BAR_HEIGHT },
  bar: { width: BAR_WIDTH, height: BAR_HEIGHT, borderRadius: radius.pill },
});
