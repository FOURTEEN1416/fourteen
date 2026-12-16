/**
 * auth 域本地控件：输入框 / 提交按钮（带 loading）/ 文字动作。
 * 颜色、字号一律走 theme 与 type；不新增依赖。
 */

import React from 'react';
import {
  ActivityIndicator,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  TextInputProps,
  View,
} from 'react-native';

import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

export function TextField({ label, hint, ...rest }: TextInputProps & { label: string; hint?: string }) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.field}>
      <Text style={[type.meta, { color: theme.textDim, marginBottom: space.xs }]}>{label}</Text>
      <TextInput
        {...rest}
        style={[
          styles.input,
          type.body,
          { color: theme.text, borderColor: theme.hair, backgroundColor: theme.surfaceAlt },
        ]}
        placeholderTextColor={theme.textDim}
      />
      {hint ? (
        <Text style={[type.meta, { color: theme.textDim, marginTop: space.xs }]}>{hint}</Text>
      ) : null}
    </View>
  );
}

export function SubmitButton({
  label,
  loading,
  disabled,
  onPress,
}: {
  label: string;
  loading?: boolean;
  disabled?: boolean;
  onPress: () => void;
}) {
  const { theme, type } = useTheme();
  const off = Boolean(disabled || loading);
  return (
    <Pressable
      onPress={onPress}
      disabled={off}
      style={[
        styles.btn,
        {
          backgroundColor: off ? theme.surfaceAlt : theme.accentSoft,
          borderWidth: 1,
          borderColor: off ? theme.line : theme.accent,
        },
      ]}
    >
      {loading ? (
        <ActivityIndicator color={theme.accent} style={styles.spinner} />
      ) : null}
      <Text style={[type.body, { color: off ? theme.textDim : theme.text, fontWeight: '600' }]}>{label}</Text>
    </Pressable>
  );
}

export function TextAction({
  label,
  onPress,
  danger,
}: {
  label: string;
  onPress: () => void;
  danger?: boolean;
}) {
  const { theme, type } = useTheme();
  return (
    <Pressable onPress={onPress} hitSlop={10}>
      <Text style={[type.body, { color: danger ? theme.danger : theme.brand }]}>{label}</Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  field: { marginBottom: space.md },
  input: {
    borderWidth: 0.5,
    borderRadius: radius.md,
    paddingHorizontal: space.md,
    paddingVertical: 10,
  },
  btn: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: space.sm,
    paddingVertical: 12,
    paddingHorizontal: space.xl,
    borderRadius: radius.md,
  },
  spinner: { marginRight: space.xs },
});
