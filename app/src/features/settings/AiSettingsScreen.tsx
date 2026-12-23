/**
 * 模型与语音 · LLM 设置（1.8.0，P1-10）：供应商链 / 模型 / BYOK 掩码输入 / 连通测试。
 *
 * - GET  /settings/llm          → {default_provider, fallback_chain, providers:[…]}
 * - PUT  /settings/llm          {provider, api_key?, base_url?, model?}
 * - POST /settings/llm/test     {provider} → {provider, ok, latency_ms, error}
 *
 * 密钥掩码：服务端恒不回显明文（api_key 恒空串）；留空即不更换已存密钥。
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
import { Ionicons } from '@expo/vector-icons';

import {
  getLlmSettings,
  maskedApiKey,
  putLlmSettings,
  testLlm,
  type LlmProviderEntry,
  type LlmSettings,
  type LlmTestResult,
} from '../../api/diagApi';
import { AppBar, ErrorState, Loading, Screen } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

export default function AiSettingsScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const [settings, setSettings] = useState<LlmSettings | null>(null);
  const [selectedKey, setSelectedKey] = useState('');
  const [baseUrl, setBaseUrl] = useState('');
  const [model, setModel] = useState('');
  const [apiKey, setApiKey] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<LlmTestResult | null>(null);

  const selectEntry = useCallback((entry: LlmProviderEntry | undefined) => {
    if (!entry) return;
    setBaseUrl(entry.api_base || '');
    setModel(entry.model || '');
    setApiKey('');
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await getLlmSettings();
      setSettings(res);
      const first = res.providers?.[0];
      const active = res.providers?.find((p) => p.key === res.default_provider) ?? first;
      setSelectedKey(active?.key ?? res.default_provider ?? '');
      selectEntry(active);
    } catch (err) {
      setError(err instanceof Error ? err.message : '没接上，再试一次');
    } finally {
      setLoading(false);
    }
  }, [selectEntry]);

  useEffect(() => {
    void load();
  }, [load]);

  const currentEntry = settings?.providers.find((p) => p.key === selectedKey);

  const onSelect = (key: string) => {
    setSelectedKey(key);
    selectEntry(settings?.providers.find((p) => p.key === key));
  };

  const save = async () => {
    if (!selectedKey) {
      Alert.alert('请选择供应商');
      return;
    }
    setSaving(true);
    try {
      await putLlmSettings({
        provider: selectedKey,
        api_key: apiKey.trim() || undefined,
        base_url: baseUrl.trim() || undefined,
        model: model.trim() || undefined,
      });
      setApiKey('');
      Alert.alert('已保存', '模型配置已更新');
      await load();
    } catch (err) {
      Alert.alert('保存没成功', err instanceof Error ? err.message : '再试一次');
    } finally {
      setSaving(false);
    }
  };

  const runTest = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      const res = await testLlm(selectedKey || settings?.default_provider || '');
      setTestResult(res);
    } catch (err) {
      setTestResult({ provider: selectedKey, ok: false, latency_ms: 0, error: err instanceof Error ? err.message : '测试没接上' });
    } finally {
      setTesting(false);
    }
  };

  return (
    <Screen padded={false}>
      <AppBar title="模型设置" onBack={onBack} />
      <KeyboardAvoidingView
        behavior={Platform.OS === 'ios' ? 'padding' : undefined}
        style={{ flex: 1 }}
      >
        {loading ? (
          <Loading label="正在读取模型配置" />
        ) : error ? (
          <ErrorState message={error} onRetry={() => void load()} />
        ) : (
          <ScrollView contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled" showsVerticalScrollIndicator={false}>
            <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
              <Text style={[styles.label, type.meta, { color: theme.text2 }]}>供应商</Text>
              <View style={styles.chipRow}>
                {(settings?.providers ?? []).map((p) => {
                  const active = p.key === selectedKey;
                  return (
                    <Pressable
                      key={p.key}
                      onPress={() => onSelect(p.key)}
                      accessibilityRole="button"
                      accessibilityState={{ selected: active }}
                      accessibilityLabel={`供应商 ${p.name}`}
                      style={[
                        styles.chip,
                        {
                          backgroundColor: active ? theme.accentSoft : theme.surface2,
                          borderColor: active ? theme.accent : theme.line,
                        },
                      ]}
                    >
                      <Text style={[type.meta, { color: active ? theme.accent : theme.text2 }]}>{p.name}</Text>
                    </Pressable>
                  );
                })}
              </View>

              <Field
                label="接口地址（Base URL）"
                value={baseUrl}
                onChangeText={setBaseUrl}
                placeholder="留空使用默认地址"
                labelText="接口地址输入框"
                keyboardType="url"
              />
              <Field
                label="模型名称"
                value={model}
                onChangeText={setModel}
                placeholder="如 deepseek-chat"
                labelText="模型名称输入框"
              />

              <View style={styles.fieldRow}>
                <Text style={[type.meta, { color: theme.text2, marginBottom: space.xs }]}>API 密钥</Text>
                <TextInput
                  value={apiKey}
                  onChangeText={setApiKey}
                  placeholder={currentEntry?.has_key ? '已保存密钥（留空不更换）' : '填入你的密钥'}
                  placeholderTextColor={theme.text3}
                  secureTextEntry
                  autoCapitalize="none"
                  autoCorrect={false}
                  style={[styles.input, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
                  accessibilityLabel="API 密钥输入框"
                />
                <Text style={[type.meta, { color: theme.text3, marginTop: space.xs }]}>
                  服务端不回显密钥明文；{currentEntry?.has_key ? `掩码：${maskedApiKey(currentEntry) || '已保存'}` : '当前未保存密钥'}
                </Text>
              </View>

              <View style={styles.actions}>
                <Pressable
                  onPress={() => void save()}
                  disabled={saving}
                  style={[
                    styles.primaryBtn,
                    { borderColor: theme.accent, backgroundColor: theme.accentSoft, opacity: saving ? 0.5 : 1 },
                  ]}
                  accessibilityRole="button"
                  accessibilityLabel="保存模型配置"
                  accessibilityState={{ disabled: saving, busy: saving }}
                >
                  <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>
                    {saving ? '保存中…' : '保存配置'}
                  </Text>
                </Pressable>
                <Pressable
                  onPress={() => void runTest()}
                  disabled={testing}
                  style={[
                    styles.outlineBtn,
                    { borderColor: theme.line, backgroundColor: theme.surface2, opacity: testing ? 0.5 : 1 },
                  ]}
                  accessibilityRole="button"
                  accessibilityLabel="测试模型连通性"
                  accessibilityState={{ disabled: testing, busy: testing }}
                >
                  <Ionicons name="pulse-outline" size={15} color={theme.accent} style={{ marginRight: space.xs }} />
                  <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>
                    {testing ? '测试中…' : '连通测试'}
                  </Text>
                </Pressable>
              </View>

              {testResult ? (
                <View
                  style={[
                    styles.result,
                    {
                      backgroundColor: theme.surface2,
                      borderColor: testResult.ok ? theme.success : theme.danger,
                    },
                  ]}
                >
                  <Ionicons
                    name={testResult.ok ? 'checkmark-circle-outline' : 'alert-circle-outline'}
                    size={18}
                    color={testResult.ok ? theme.success : theme.danger}
                  />
                  <View style={{ flex: 1 }}>
                    <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>
                      {testResult.ok ? '连接正常' : '连接失败'}
                    </Text>
                    {testResult.error ? (
                      <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>{testResult.error}</Text>
                    ) : null}
                    {typeof testResult.latency_ms === 'number' && testResult.latency_ms > 0 ? (
                      <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>
                        延迟 {testResult.latency_ms} ms
                      </Text>
                    ) : null}
                  </View>
                </View>
              ) : null}
            </View>
          </ScrollView>
        )}
      </KeyboardAvoidingView>
    </Screen>
  );
}

function Field({
  label,
  value,
  onChangeText,
  placeholder,
  labelText,
  keyboardType,
  autoCorrect = false,
}: {
  label: string;
  value: string;
  onChangeText: (v: string) => void;
  placeholder?: string;
  labelText: string;
  keyboardType?: 'url' | 'default';
  autoCorrect?: boolean;
}) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.fieldRow}>
      <Text style={[type.meta, { color: theme.text2, marginBottom: space.xs }]}>{label}</Text>
      <TextInput
        value={value}
        onChangeText={onChangeText}
        placeholder={placeholder}
        placeholderTextColor={theme.text3}
        autoCapitalize="none"
        autoCorrect={autoCorrect}
        keyboardType={keyboardType}
        style={[styles.input, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
        accessibilityLabel={labelText}
      />
    </View>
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
    minHeight: 44,
    fontSize: 16,
  },
  actions: { gap: space.sm, paddingVertical: space.md },
  primaryBtn: {
    height: 44,
    borderRadius: radius.button,
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: 1,
  },
  outlineBtn: {
    height: 44,
    borderRadius: radius.button,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: 1,
  },
  result: {
    flexDirection: 'row',
    gap: space.sm,
    alignItems: 'flex-start',
    padding: space.md,
    borderRadius: radius.bubble,
    borderWidth: StyleSheet.hairlineWidth,
    marginTop: space.sm,
  },
});
