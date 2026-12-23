/**
 * 语音供应商（1.8.0，P1-10）：GET/PUT /settings/voice-provider。
 *
 * - GET → {voice: {enabled, current_engine, available_engines, health}}
 * - PUT body {engine, model}；保存后回读刷新。
 */

import React, { useCallback, useEffect, useState } from 'react';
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

import {
  getVoiceProvider,
  putVoiceProvider,
  type VoiceProviderSettings,
} from '../../api/diagApi';
import { AppBar, ErrorState, Loading, Screen } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

export default function VoiceProviderScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const [settings, setSettings] = useState<VoiceProviderSettings | null>(null);
  const [engine, setEngine] = useState('');
  const [model, setModel] = useState('');
  const [saving, setSaving] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await getVoiceProvider();
      setSettings(res);
      setEngine(res.voice.current_engine ?? '');
      setModel('');
    } catch (err) {
      setError(err instanceof Error ? err.message : '没接上，再试一次');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const status = settings?.voice;
  const available = status?.available_engines ?? [];

  const save = async () => {
    if (!engine) {
      Alert.alert('请选择语音引擎');
      return;
    }
    setSaving(true);
    try {
      await putVoiceProvider({ engine, model: model.trim() || undefined });
      Alert.alert('已保存', '语音配置已更新');
      await load();
    } catch (err) {
      Alert.alert('保存没成功', err instanceof Error ? err.message : '再试一次');
    } finally {
      setSaving(false);
    }
  };

  return (
    <Screen padded={false}>
      <AppBar title="语音供应商" onBack={onBack} />
      <KeyboardAvoidingView
        behavior={Platform.OS === 'ios' ? 'padding' : undefined}
        style={{ flex: 1 }}
      >
        {loading ? (
          <Loading label="正在读取语音配置" />
        ) : error ? (
          <ErrorState message={error} onRetry={() => void load()} />
        ) : (
          <ScrollView contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled" showsVerticalScrollIndicator={false}>
            <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
              <Text style={[styles.label, type.meta, { color: theme.text2 }]}>引擎</Text>
              <View style={styles.chipRow}>
                {available.map((e) => {
                  const active = e === engine;
                  return (
                    <Pressable
                      key={e}
                      onPress={() => setEngine(e)}
                      accessibilityRole="button"
                      accessibilityState={{ selected: active }}
                      accessibilityLabel={`语音引擎 ${e}`}
                      style={[
                        styles.chip,
                        {
                          backgroundColor: active ? theme.accentSoft : theme.surface2,
                          borderColor: active ? theme.accent : theme.line,
                        },
                      ]}
                    >
                      <Text style={[type.meta, { color: active ? theme.accent : theme.text2 }]}>{e}</Text>
                    </Pressable>
                  );
                })}
                {available.length === 0 ? (
                  <Text style={[type.meta, { color: theme.text3 }]}>当前没有可用引擎</Text>
                ) : null}
              </View>

              <View style={styles.fieldRow}>
                <Text style={[type.meta, { color: theme.text2, marginBottom: space.xs }]}>音色 / 模型</Text>
                <TextInput
                  value={model}
                  onChangeText={setModel}
                  placeholder="留空使用默认音色"
                  placeholderTextColor={theme.text3}
                  autoCapitalize="none"
                  autoCorrect={false}
                  style={[styles.input, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
                  accessibilityLabel="音色或模型输入框"
                />
              </View>

              <View style={[styles.status, { backgroundColor: theme.surface2, borderColor: theme.line }]}>
                <View style={{ flex: 1, minWidth: 0 }}>
                  <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>服务状态</Text>
                  <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>
                    当前引擎：{status?.current_engine ?? '未设置'}
                  </Text>
                </View>
                <View style={styles.dotRow}>
                  <View
                    style={[
                      styles.dot,
                      { backgroundColor: status?.enabled ? theme.success : theme.text3 },
                    ]}
                  />
                  <Text style={[type.meta, { color: status?.enabled ? theme.success : theme.text3 }]}>
                    {status?.enabled ? '运行中' : '已停用'}
                  </Text>
                </View>
              </View>

              <Pressable
                onPress={() => void save()}
                disabled={saving}
                style={[
                  styles.primaryBtn,
                  { borderColor: theme.accent, backgroundColor: theme.accentSoft, opacity: saving ? 0.5 : 1 },
                ]}
                accessibilityRole="button"
                accessibilityLabel="保存语音配置"
                accessibilityState={{ disabled: saving, busy: saving }}
              >
                <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>
                  {saving ? '保存中…' : '保存配置'}
                </Text>
              </Pressable>
            </View>
          </ScrollView>
        )}
      </KeyboardAvoidingView>
    </Screen>
  );
}

const styles = StyleSheet.create({
  body: { paddingHorizontal: space.lg, paddingTop: space.md, paddingBottom: 80 },
  card: { borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, overflow: 'hidden' },
  label: { marginBottom: space.sm },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm, marginBottom: space.sm },
  chip: {
    paddingHorizontal: space.md,
    height: 32,
    borderRadius: radius.button,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  fieldRow: { paddingVertical: space.sm },
  input: {
    borderRadius: radius.input ?? 8,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 16,
  },
  status: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    padding: space.md,
    borderRadius: radius.bubble,
    borderWidth: StyleSheet.hairlineWidth,
    marginVertical: space.md,
  },
  dotRow: { flexDirection: 'row', alignItems: 'center', gap: space.xs },
  dot: { width: 10, height: 10, borderRadius: 5 },
  primaryBtn: {
    height: 44,
    borderRadius: radius.button,
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: 1,
  },
});
