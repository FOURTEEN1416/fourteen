/**
 * 关于（1.8.0，P2-6）：版本 / 构建 / 服务器时间 / 健康详情 / 检查更新。
 *
 * GET /version → {version, build, server_time(epoch 秒), health:{db,llm,voice}}
 * 检查更新即重新拉取版本信息；商店更新由安装包渠道完成，本端不做静默下载。
 */

import React, { useCallback, useEffect, useState } from 'react';
import { Pressable, RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';

import { getVersion, type VersionInfo } from '../../api/diagApi';
import { AppBar, ErrorState, Loading, Screen } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

function healthText(value: unknown): { label: string; ok: boolean } {
  if (typeof value === 'boolean') return value ? { label: '正常', ok: true } : { label: '不可用', ok: false };
  if (value === null || value === undefined) return { label: '未知', ok: false };
  if (typeof value === 'object') {
    const v = value as Record<string, unknown>;
    const ok = v.ok === true || v.healthy === true || v.status === 'ok';
    return { label: ok ? '正常' : '不可用', ok };
  }
  const s = String(value);
  const ok = s === 'ok' || s === 'up' || s === 'true';
  return { label: ok ? '正常' : s, ok };
}

function formatTime(epoch: number | null | undefined): string {
  if (!epoch) return '—';
  const ts = epoch < 1e12 ? epoch * 1000 : epoch;
  const date = new Date(ts);
  if (Number.isNaN(date.getTime())) return '—';
  const pad = (n: number) => (n < 10 ? `0${n}` : String(n));
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

export default function AboutScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const [info, setInfo] = useState<VersionInfo | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await getVersion();
      setInfo(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : '版本信息没接上，再试一次');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const checkUpdate = async () => {
    setChecking(true);
    setNotice(null);
    try {
      const res = await getVersion();
      setInfo(res);
      setNotice(`当前版本 ${res.version}（构建 ${res.build || '—'}），已是最新版本`);
    } catch (err) {
      setNotice(err instanceof Error ? err.message : '检查更新没接上');
    } finally {
      setChecking(false);
    }
  };

  const healthRows: Array<{ key: string; label: string }> = [
    { key: 'db', label: '数据库' },
    { key: 'llm', label: '模型服务' },
    { key: 'voice', label: '语音服务' },
  ];

  return (
    <Screen padded={false}>
      <AppBar title="关于" onBack={onBack} />
      {loading ? (
        <Loading label="正在读取版本信息" />
      ) : error ? (
        <ErrorState message={error} onRetry={() => void load()} />
      ) : (
        <ScrollView
          contentContainerStyle={styles.body}
          showsVerticalScrollIndicator={false}
          refreshControl={
            <RefreshControl
              refreshing={refreshing}
              onRefresh={() => {
                setRefreshing(true);
                void load();
              }}
              colors={[theme.accent]}
              tintColor={theme.accent}
            />
          }
        >
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <View style={styles.brandRow}>
              <Text style={[type.title, { color: theme.text, fontSize: 22 }]}>唯一的你</Text>
              <Text style={[type.meta, { color: theme.text3 }]}>
                v{info?.version ?? '—'}
                {info?.build ? ` · 构建 ${info.build}` : ''}
              </Text>
            </View>
            <View style={[styles.divider, { backgroundColor: theme.line }]} />
            <Row label="服务器时间" value={formatTime(info?.server_time)} />
            <Row label="健康详情" value="见下方" />
            <View style={styles.healthBlock}>
              {healthRows.map((row, idx) => {
                const health = info?.health as Record<string, unknown> | undefined;
                const stat = healthText(health?.[row.key]);
                return (
                  <View key={row.key} style={styles.healthRow}>
                    {idx > 0 ? <View style={[styles.healthDivider, { backgroundColor: theme.line }]} /> : null}
                    <Text style={[type.body, { color: theme.text2, flex: 1, minWidth: 0 }]}>{row.label}</Text>
                    <Text
                      style={[type.body, { color: stat.ok ? theme.success : theme.danger, fontWeight: '600', flexShrink: 0 }]}
                    >
                      {stat.label}
                    </Text>
                  </View>
                );
              })}
            </View>
          </View>

          <Pressable
            onPress={() => void checkUpdate()}
            disabled={checking}
            style={[styles.checkBtn, { borderColor: theme.line, backgroundColor: theme.surface2 }]}
            accessibilityRole="button"
            accessibilityLabel="检查更新"
            accessibilityState={{ disabled: checking, busy: checking }}
          >
            <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>
              {checking ? '检查中…' : '检查更新'}
            </Text>
          </Pressable>

          {notice ? (
            <Text style={[type.meta, { color: theme.text3, textAlign: 'center', marginTop: space.md }]}>{notice}</Text>
          ) : null}
        </ScrollView>
      )}
    </Screen>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.row}>
      <Text style={[type.meta, { color: theme.text2, flex: 1, minWidth: 0 }]}>{label}</Text>
      <Text style={[type.body, { color: theme.text, flexShrink: 0 }]}>{value}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  body: { paddingHorizontal: space.lg, paddingTop: space.md, paddingBottom: 80 },
  card: { borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, overflow: 'hidden' },
  brandRow: {
    flexDirection: 'row',
    alignItems: 'baseline',
    justifyContent: 'space-between',
    paddingHorizontal: space.lg,
    paddingVertical: space.lg,
  },
  divider: { height: StyleSheet.hairlineWidth },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    minHeight: 48,
    paddingHorizontal: space.lg,
  },
  healthBlock: { paddingHorizontal: space.lg, paddingVertical: space.sm },
  healthRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', minHeight: 40 },
  healthDivider: { height: StyleSheet.hairlineWidth, marginVertical: 6 },
  checkBtn: {
    height: 44,
    borderRadius: radius.button,
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: StyleSheet.hairlineWidth,
    marginTop: space.md,
  },
});
