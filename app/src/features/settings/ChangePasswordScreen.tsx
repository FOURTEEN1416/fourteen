/**
 * 修改密码（1.8.0，P0-1）：真实调用 POST /account/password。
 *
 * 校验：原密码必填；新密码 ≥8 位且与原密码不同；两次输入一致。
 * 成功后提示用新密码登录（服务端会撤销其余会话）。
 */

import React, { useState } from 'react';
import {
  Alert,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { changePassword } from '../../api/accountApi';
import { AppBar, Screen } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

export default function ChangePasswordScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const [oldPassword, setOldPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const submit = async () => {
    if (!oldPassword) {
      Alert.alert('请输入原密码');
      return;
    }
    if (newPassword.length < 8) {
      Alert.alert('新密码太短', '至少 8 位');
      return;
    }
    if (newPassword === oldPassword) {
      Alert.alert('新密码不能和原密码一样');
      return;
    }
    if (newPassword !== confirm) {
      Alert.alert('两次输入不一致', '请再确认一次新密码');
      return;
    }
    setSubmitting(true);
    try {
      await changePassword({ old_password: oldPassword, new_password: newPassword });
      Alert.alert('密码已修改', '下次登录请使用新密码', [
        { text: '好', onPress: onBack },
      ]);
    } catch (err) {
      Alert.alert('修改没成功', err instanceof Error ? err.message : '再试一次');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Screen padded={false}>
      <AppBar title="修改密码" onBack={onBack} />
      <KeyboardAvoidingView
        behavior={Platform.OS === 'ios' ? 'padding' : undefined}
        style={{ flex: 1 }}
      >
        <ScrollView contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled" showsVerticalScrollIndicator={false}>
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <Field
              label="原密码"
              value={oldPassword}
              onChangeText={setOldPassword}
              secure
              placeholder="输入当前密码"
              labelText="原密码输入框"
            />
            <Field
              label="新密码"
              value={newPassword}
              onChangeText={setNewPassword}
              secure
              placeholder="至少 8 位"
              labelText="新密码输入框"
            />
            <Field
              label="确认新密码"
              value={confirm}
              onChangeText={setConfirm}
              secure
              placeholder="再输入一次"
              labelText="确认新密码输入框"
            />
            <View style={styles.footer}>
              <Pressable
                onPress={() => void submit()}
                disabled={submitting}
                style={[
                  styles.primaryBtn,
                  { borderColor: theme.accent, backgroundColor: theme.accentSoft, opacity: submitting ? 0.5 : 1 },
                ]}
                accessibilityRole="button"
                accessibilityLabel="保存新密码"
                accessibilityState={{ disabled: submitting, busy: submitting }}
              >
                <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>
                  {submitting ? '保存中…' : '保存'}
                </Text>
              </Pressable>
              <Text style={[type.meta, { color: theme.text3, textAlign: 'center', marginTop: space.sm }]}>
                修改后其他设备上的登录会失效，需要重新登录
              </Text>
            </View>
          </View>
        </ScrollView>
      </KeyboardAvoidingView>
    </Screen>
  );
}

function Field({
  label,
  value,
  onChangeText,
  placeholder,
  secure,
  labelText,
}: {
  label: string;
  value: string;
  onChangeText: (v: string) => void;
  placeholder?: string;
  secure?: boolean;
  labelText: string;
}) {
  const { theme, type } = useTheme();
  const [show, setShow] = useState(false);
  const hidden = secure && !show;
  return (
    <View style={styles.fieldRow}>
      <Text style={[type.meta, { color: theme.text2, marginBottom: space.xs }]}>{label}</Text>
      <View style={[styles.inputRow, { borderColor: theme.line, backgroundColor: theme.surface2 }]}>
        <TextInput
          value={value}
          onChangeText={onChangeText}
          placeholder={placeholder}
          placeholderTextColor={theme.text3}
          secureTextEntry={hidden}
          autoCapitalize="none"
          autoCorrect={false}
          style={[styles.input, { color: theme.text }]}
          accessibilityLabel={labelText}
        />
        <Pressable
          onPress={() => setShow((v) => !v)}
          accessibilityRole="button"
          accessibilityLabel={hidden ? '显示密码' : '隐藏密码'}
          hitSlop={space.sm}
        >
          <Ionicons name={hidden ? 'eye-outline' : 'eye-off-outline'} size={18} color={theme.text3} />
        </Pressable>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  body: { paddingHorizontal: space.lg, paddingTop: space.md, paddingBottom: 80 },
  card: { borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, overflow: 'hidden' },
  fieldRow: { paddingVertical: space.sm, paddingHorizontal: space.lg },
  inputRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    minHeight: 44,
    borderRadius: radius.input ?? 8,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 12,
  },
  input: {
    flex: 1,
    paddingVertical: 10,
    fontSize: 16,
  },
  footer: { paddingHorizontal: space.lg, paddingVertical: space.md },
  primaryBtn: {
    height: 44,
    borderRadius: radius.button,
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: 1,
  },
});
