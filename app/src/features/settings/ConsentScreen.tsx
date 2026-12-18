/**
 * 协议与同意（1.8.0，P0-1）：状态 / 版本 / 撤回 / 重新同意。
 *
 * - GET    /account/consent   → {agreed, agreement_version, agreed_at}
 * - DELETE /account/consent   撤回同意
 * - 重新同意复用既有 acceptConsent(version)（POST /me/consent，真实调用）。
 */

import React, { useCallback, useEffect, useState } from 'react';
import { Alert, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import { acceptConsent } from '../../api/client';
import { getConsentState, withdrawConsent, type ConsentState } from '../../api/accountApi';
import { AppBar, EmptyState, ErrorState, Loading, Screen } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

function formatAgreedAt(at: string | null): string {
  if (!at) return '—';
  const date = new Date(typeof at === 'string' ? at : Number(at) * 1000);
  if (Number.isNaN(date.getTime())) return '—';
  const pad = (n: number) => (n < 10 ? `0${n}` : String(n));
  return `${date.getFullYear()}/${pad(date.getMonth() + 1)}/${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export default function ConsentScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const [state, setState] = useState<ConsentState | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await getConsentState();
      setState(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : '没接上，再试一次');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const agree = async () => {
    if (!state) return;
    setBusy(true);
    try {
      await acceptConsent(state.agreement_version);
      await load();
    } catch (err) {
      Alert.alert('同意没记录上', err instanceof Error ? err.message : '再试一次');
    } finally {
      setBusy(false);
    }
  };

  const withdraw = () => {
    Alert.alert('撤回同意', '撤回后将按未同意状态处理，部分功能会受限。确定撤回吗？', [
      { text: '再想想', style: 'cancel' },
      {
        text: '撤回',
        style: 'destructive',
        onPress: async () => {
          setBusy(true);
          try {
            await withdrawConsent();
            await load();
          } catch (err) {
            Alert.alert('撤回没成功', err instanceof Error ? err.message : '再试一次');
          } finally {
            setBusy(false);
          }
        },
      },
    ]);
  };

  return (
    <Screen padded={false}>
      <AppBar title="协议与同意" onBack={onBack} />
      {loading ? (
        <Loading label="正在读取同意状态" />
      ) : error ? (
        <ErrorState message={error} onRetry={() => void load()} />
      ) : !state ? (
        <EmptyState title="暂无状态" description="服务器没有返回同意记录" />
      ) : (
        <ScrollView contentContainerStyle={styles.body} showsVerticalScrollIndicator={false}>
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <View style={styles.row}>
              <Text style={[type.body, { color: theme.text, fontSize: 16 }]}>同意状态</Text>
              <Text
                style={[
                  type.meta,
                  { color: state.agreed ? theme.success : theme.danger, fontWeight: '600' },
                ]}
              >
                {state.agreed ? '已同意' : '未同意'}
              </Text>
            </View>
            <Divider />
            <View style={styles.row}>
              <Text style={[type.body, { color: theme.text, fontSize: 16 }]}>协议版本</Text>
              <Text style={[type.meta, { color: theme.text2 }]}>{state.agreement_version || '—'}</Text>
            </View>
            <Divider />
            <View style={styles.row}>
              <Text style={[type.body, { color: theme.text, fontSize: 16 }]}>同意时间</Text>
              <Text style={[type.meta, { color: theme.text2 }]}>{formatAgreedAt(state.agreed_at)}</Text>
            </View>
          </View>

          <Text style={[type.meta, { color: theme.text3, marginTop: space.md, lineHeight: 20 }]}>
            继续使用即表示你已阅读并同意服务协议与隐私说明；你的聊天记录、角色卡与记忆数据按账号严格隔离，不会外泄给其他用户。
          </Text>

          <View style={styles.actions}>
            {state.agreed ? (
              <Pressable
                onPress={withdraw}
                disabled={busy}
                style={[
                  styles.outlineBtn,
                  { borderColor: theme.danger, opacity: busy ? 0.5 : 1 },
                ]}
                accessibilityRole="button"
                accessibilityLabel="撤回同意"
                accessibilityState={{ disabled: busy }}
              >
                <Text style={[type.body, { color: theme.danger, fontWeight: '600' }]}>撤回同意</Text>
              </Pressable>
            ) : (
              <Pressable
                onPress={() => void agree()}
                disabled={busy}
                style={[
                  styles.primaryBtn,
                  { borderColor: theme.accent, backgroundColor: theme.accentSoft, opacity: busy ? 0.5 : 1 },
                ]}
                accessibilityRole="button"
                accessibilityLabel="重新同意协议"
                accessibilityState={{ disabled: busy }}
              >
                <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>
                  {busy ? '处理中…' : '同意协议'}
                </Text>
              </Pressable>
            )}
          </View>
        </ScrollView>
      )}
    </Screen>
  );
}

function Divider() {
  const { theme } = useTheme();
  return <View style={[styles.divider, { backgroundColor: theme.line }]} />;
}

const styles = StyleSheet.create({
  body: { paddingHorizontal: space.lg, paddingTop: space.md, paddingBottom: 60 },
  card: { borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, overflow: 'hidden' },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: space.md,
    minHeight: 54,
    paddingHorizontal: space.lg,
    paddingVertical: 10,
  },
  divider: { height: StyleSheet.hairlineWidth, marginLeft: space.lg },
  actions: { marginTop: space.lg, gap: space.sm },
  primaryBtn: {
    height: 42,
    borderRadius: radius.button,
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: 1,
  },
  outlineBtn: {
    height: 42,
    borderRadius: radius.button,
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: 1,
  },
});
