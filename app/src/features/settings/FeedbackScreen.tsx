/**
 * 意见反馈（1.8.0，P2-6）：POST /support/feedback。
 *
 * 类型选择 + 正文 + 可选联系方式；提交后展示回执（receipt_id）。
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

import { postFeedback } from '../../api/diagApi';
import { AppBar, Screen } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

const KINDS = [
  { key: 'bug', label: '问题反馈' },
  { key: 'suggestion', label: '功能建议' },
  { key: 'complaint', label: '体验投诉' },
  { key: 'other', label: '其他' },
] as const;

export default function FeedbackScreen({
  onBack,
  initialKind,
  initialContent,
}: {
  onBack: () => void;
  /** 预填类型（例如从聊天信息页「投诉」进来是 complaint） */
  initialKind?: string;
  /** 预填描述（带上角色 / 会话上下文，方便定位） */
  initialContent?: string;
}) {
  const { theme, type } = useTheme();
  const [kind, setKind] = useState<string>(
    initialKind && KINDS.some((k) => k.key === initialKind) ? initialKind : KINDS[0].key,
  );
  const [content, setContent] = useState(initialContent ?? '');
  const [contact, setContact] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [receipt, setReceipt] = useState<string | null>(null);

  const submit = async () => {
    if (content.trim().length < 5) {
      Alert.alert('再写几句', '反馈内容至少 5 个字，方便我们定位问题');
      return;
    }
    setSubmitting(true);
    try {
      const res = await postFeedback({
        kind,
        content: content.trim(),
        contact: contact.trim() || undefined,
      });
      setReceipt(res.receipt_id);
      setContent('');
      setContact('');
    } catch (err) {
      Alert.alert('提交没成功', err instanceof Error ? err.message : '再试一次');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Screen padded={false}>
      <AppBar title="意见反馈" onBack={onBack} />
      <KeyboardAvoidingView
        behavior={Platform.OS === 'ios' ? 'padding' : undefined}
        style={{ flex: 1 }}
      >
        <ScrollView contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled" showsVerticalScrollIndicator={false}>
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <Text style={[styles.label, type.meta, { color: theme.text2 }]}>类型</Text>
            <View style={styles.chipRow}>
              {KINDS.map((k) => {
                const active = k.key === kind;
                return (
                  <Pressable
                    key={k.key}
                    onPress={() => setKind(k.key)}
                    accessibilityRole="button"
                    accessibilityState={{ selected: active }}
                    accessibilityLabel={`反馈类型 ${k.label}`}
                    style={[
                      styles.chip,
                      {
                        backgroundColor: active ? theme.accentSoft : theme.surface2,
                        borderColor: active ? theme.accent : theme.line,
                      },
                    ]}
                  >
                    <Text style={[type.meta, { color: active ? theme.accent : theme.text2 }]}>{k.label}</Text>
                  </Pressable>
                );
              })}
            </View>

            <Text style={[styles.label, type.meta, { color: theme.text2, marginTop: space.sm }]}>描述</Text>
            <TextInput
              value={content}
              onChangeText={setContent}
              placeholder="遇到了什么问题，希望怎么改进"
              placeholderTextColor={theme.text3}
              multiline
              numberOfLines={5}
              style={[
                styles.textarea,
                { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line },
              ]}
              accessibilityLabel="反馈描述输入框"
            />

            <Text style={[styles.label, type.meta, { color: theme.text2, marginTop: space.sm }]}>联系方式（选填）</Text>
            <TextInput
              value={contact}
              onChangeText={setContact}
              placeholder="邮箱或其他可联系到你的方式"
              placeholderTextColor={theme.text3}
              autoCapitalize="none"
              style={[styles.input, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
              accessibilityLabel="联系方式输入框"
            />

            <Pressable
              onPress={() => void submit()}
              disabled={submitting}
              style={[
                styles.primaryBtn,
                { borderColor: theme.accent, backgroundColor: theme.accentSoft, opacity: submitting ? 0.5 : 1 },
              ]}
              accessibilityRole="button"
              accessibilityLabel="提交反馈"
              accessibilityState={{ disabled: submitting }}
            >
              <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>
                {submitting ? '提交中…' : '提交反馈'}
              </Text>
            </Pressable>

            {receipt ? (
              <View style={[styles.receipt, { backgroundColor: theme.success + '14', borderColor: theme.success }]}>
                <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>已收到你的反馈</Text>
                <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>回执编号：{receipt}</Text>
              </View>
            ) : null}
          </View>
        </ScrollView>
      </KeyboardAvoidingView>
    </Screen>
  );
}

const styles = StyleSheet.create({
  body: { paddingHorizontal: space.lg, paddingTop: space.md, paddingBottom: 80 },
  card: { borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, overflow: 'hidden' },
  label: { marginBottom: space.sm },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm },
  chip: {
    paddingHorizontal: space.md,
    height: 32,
    borderRadius: radius.button,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  input: {
    borderRadius: radius.input ?? 8,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 12,
    paddingVertical: 10,
    minHeight: 44,
    fontSize: 16,
  },
  textarea: {
    borderRadius: radius.input ?? 8,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 16,
    minHeight: 110,
    textAlignVertical: 'top',
  },
  primaryBtn: {
    height: 44,
    borderRadius: radius.button,
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: 1,
    marginTop: space.md,
  },
  receipt: {
    padding: space.md,
    borderRadius: radius.bubble,
    borderWidth: StyleSheet.hairlineWidth,
    marginTop: space.md,
  },
});
