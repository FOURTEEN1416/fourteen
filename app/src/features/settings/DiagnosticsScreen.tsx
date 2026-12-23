/**
 * 运行状态（1.9.0 由「诊断日志」重做）：GET /settings/logs + GET /version。
 *
 * 默认界面只给普通用户看得懂的状态与提醒：服务连接、最近检查时间、
 * 聚合后的人话提醒（同类合并 + 次数 + 最近时间）。原始技术日志只放在底部
 * 默认收起的「开发者详情」里，供排障复制；不暴露 URL / session / msg_id /
 * 工具名 / 缓存 TTL 等内部细节。
 */

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Clipboard,
  Platform,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import {
  getDiagnosticsLogs,
  getVersion,
  type LogEntry,
  type VersionInfo,
} from '../../api/diagApi';
import { AppBar, ErrorState, Loading, Screen } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

import {
  analyzeDiagnostics,
  friendlyLogTime,
  type DiagnosticsIssue,
  type DiagnosticsTone,
} from './diagnosticsModel';

function clockText(ms: number): string {
  const d = new Date(ms);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

function toneColor(tone: DiagnosticsTone, theme: { success: string; warning: string; danger: string }): string {
  if (tone === 'action') return theme.danger;
  if (tone === 'notice') return theme.warning;
  return theme.success;
}

function developerLine(entry: LogEntry): string {
  const time = friendlyLogTime(entry.time);
  const level = String(entry.level || '').trim().toUpperCase();
  const module = String(entry.module || '').trim();
  const head = [time, level, module ? `[${module}]` : ''].filter(Boolean).join(' ');
  const msg = String(entry.msg || '');
  return head ? `${head}  ${msg}` : msg;
}

interface ActionButtonsProps {
  issue: DiagnosticsIssue;
  onRetry: () => void;
  onCopy: () => void;
  retrying: boolean;
}

function IssueActions({ issue, onRetry, onCopy, retrying }: ActionButtonsProps) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.actions}>
      {issue.retryable ? (
        <Pressable
          onPress={onRetry}
          disabled={retrying}
          accessibilityRole="button"
          accessibilityLabel="重试"
          accessibilityState={{ disabled: retrying, busy: retrying }}
          style={({ pressed }) => [
            styles.actionBtn,
            {
              backgroundColor: pressed ? theme.accentSoft : theme.surface,
              borderColor: theme.accent,
              opacity: retrying ? 0.6 : 1,
            },
          ]}
        >
          <Text style={[type.meta, { color: theme.accent, fontWeight: '600' }]}>
            {retrying ? '正在重试…' : '重试'}
          </Text>
        </Pressable>
      ) : null}
      <Pressable
        onPress={onCopy}
        accessibilityRole="button"
        accessibilityLabel="复制信息反馈"
        style={({ pressed }) => [
          styles.actionBtn,
          {
            backgroundColor: pressed ? theme.surface2 : theme.surface,
            borderColor: theme.line,
          },
        ]}
      >
        <Text style={[type.meta, { color: theme.text2, fontWeight: '600' }]}>复制信息反馈</Text>
      </Pressable>
    </View>
  );
}

export default function DiagnosticsScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const [items, setItems] = useState<LogEntry[]>([]);
  const [version, setVersion] = useState<VersionInfo | null>(null);
  const [checkedAtMs, setCheckedAtMs] = useState<number>(() => Date.now());
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [devOpen, setDevOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const copyTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const load = useCallback(async (mode: 'initial' | 'refresh') => {
    if (mode === 'initial') setLoading(true);
    else setRefreshing(true);
    setError(null);

    const [logsRes, versionRes] = await Promise.allSettled([
      getDiagnosticsLogs(200),
      getVersion(),
    ]);

    if (logsRes.status === 'fulfilled') {
      setItems(logsRes.value.items ?? []);
    } else {
      const reason = logsRes.reason;
      setError(reason instanceof Error ? reason.message : '运行状态没接上，再试一次');
    }
    if (versionRes.status === 'fulfilled') {
      setVersion(versionRes.value);
      const serverMs = Number(versionRes.value.server_time) * 1000;
      setCheckedAtMs(Number.isFinite(serverMs) && serverMs > 0 ? serverMs : Date.now());
    } else {
      setVersion(null);
      setCheckedAtMs(Date.now());
    }
    setLoading(false);
    setRefreshing(false);
  }, []);

  useEffect(() => {
    void load('initial');
  }, [load]);

  useEffect(
    () => () => {
      if (copyTimer.current) clearTimeout(copyTimer.current);
    },
    [],
  );

  const checkedAt = useMemo(() => clockText(checkedAtMs), [checkedAtMs]);
  const summary = useMemo(() => analyzeDiagnostics(items, checkedAt), [items, checkedAt]);

  const serviceOk = version !== null && version.health.db && version.health.llm;
  const serviceIssue: DiagnosticsIssue | null = serviceOk
    ? null
    : {
        key: 'service-connection',
        title: '服务连接暂时没接上',
        detail: '暂时连不上服务，可能影响聊天。请检查网络后再试一次。',
        category: '网络连接',
        tone: 'action',
        count: 1,
        latestTime: checkedAt,
        suggestion: '检查网络后点重试；一直没恢复就复制信息反馈。',
        retryable: true,
      };

  const visibleIssues = serviceIssue ? [serviceIssue, ...summary.issues] : summary.issues;
  const overallTone: DiagnosticsTone = serviceIssue ? 'action' : summary.tone;
  const overallHeadline = serviceIssue ? '需要处理' : summary.headline;

  const copyPayload = serviceIssue
    ? `服务连接：异常（${checkedAt}）\n${summary.developerText}`
    : summary.developerText;

  const copyInfo = useCallback(() => {
    try {
      Clipboard.setString(copyPayload);
      setCopied(true);
      if (copyTimer.current) clearTimeout(copyTimer.current);
      copyTimer.current = setTimeout(() => setCopied(false), 2600);
    } catch {
      setCopied(false);
    }
  }, [copyPayload]);

  const retry = useCallback(() => {
    void load('refresh');
  }, [load]);

  return (
    <Screen padded={false}>
      <AppBar title="运行状态" subtitle="看看她是否正常在线" onBack={onBack} />
      {loading ? (
        <Loading label="正在检查运行状态" />
      ) : error ? (
        <ErrorState message={error} onRetry={() => void load('initial')} />
      ) : (
        <ScrollView
          contentContainerStyle={styles.body}
          showsVerticalScrollIndicator={false}
          refreshControl={
            <RefreshControl
              refreshing={refreshing}
              onRefresh={() => void load('refresh')}
              colors={[theme.accent]}
              tintColor={theme.accent}
            />
          }
        >
          {/* 顶部总览 */}
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <Text style={[type.meta, { color: theme.text3 }]}>当前状态</Text>
            <View style={styles.headlineRow}>
              <View style={[styles.dot, { backgroundColor: toneColor(overallTone, theme) }]} />
              <Text style={[type.title, { color: theme.text, flex: 1, minWidth: 0 }]}>
                {overallHeadline}
              </Text>
            </View>
            <View style={[styles.divider, { backgroundColor: theme.line }]} />
            <View style={styles.metaRow}>
              <Text style={[type.meta, { color: theme.text3 }]}>服务连接</Text>
              <Text
                style={[
                  type.meta,
                  { color: serviceOk ? theme.success : theme.danger, fontWeight: '600' },
                ]}
              >
                {serviceOk ? '正常' : '异常'}
              </Text>
            </View>
            <View style={styles.metaRow}>
              <Text style={[type.meta, { color: theme.text3 }]}>最近检查时间</Text>
              <Text style={[type.meta, { color: theme.text2 }]}>{checkedAt}</Text>
            </View>
          </View>

          {copied ? (
            <View
              style={[styles.copiedBar, { backgroundColor: theme.accentSoft, borderColor: theme.line }]}
              accessibilityLiveRegion="polite"
            >
              <Ionicons name="checkmark-circle-outline" size={16} color={theme.accent} />
              <Text style={[type.meta, { color: theme.text, flex: 1, minWidth: 0 }]}>
                已复制，可以到「意见反馈」里粘贴给我们。
              </Text>
            </View>
          ) : null}

          {/* 最近提醒 / 异常 */}
          <Text style={[styles.section, type.eyebrow, { color: theme.text2 }]}>最近提醒</Text>
          {visibleIssues.length === 0 ? (
            <View style={[styles.emptyCard, { backgroundColor: theme.surface, borderColor: theme.line }]}>
              <View style={[styles.emptyIcon, { backgroundColor: theme.surface2 }]}>
                <Ionicons name="leaf-outline" size={22} color={theme.success} />
              </View>
              <Text style={[type.body, { color: theme.text, textAlign: 'center', fontWeight: '600' }]}>
                一切正常，最近没有需要你处理的问题
              </Text>
              <Text style={[type.meta, { color: theme.text3, textAlign: 'center', marginTop: space.xs }]}>
                她在线的时候，这里不会打扰你。
              </Text>
            </View>
          ) : (
            visibleIssues.map((issue) => {
              const color = toneColor(issue.tone, theme);
              return (
                <View
                  key={issue.key}
                  style={[styles.issueCard, { backgroundColor: theme.surface, borderColor: theme.line }]}
                >
                  <View style={[styles.issueBar, { backgroundColor: color }]} />
                  <View style={styles.issueBody}>
                    <View style={styles.issueHead}>
                      <Text style={[type.body, { color: theme.text, fontWeight: '600', flex: 1, minWidth: 0 }]}>
                        {issue.title}
                      </Text>
                      <View style={[styles.categoryPill, { backgroundColor: theme.surface2, borderColor: theme.line }]}>
                        <Text style={[type.meta, { color: theme.text3, fontSize: 11 }]}>
                          {issue.category}
                        </Text>
                      </View>
                    </View>
                    <Text style={[type.meta, { color: theme.text3, marginTop: 4 }]}>
                      出现 {issue.count} 次 · 最近 {issue.latestTime || '刚刚'}
                    </Text>
                    <Text style={[type.body, { color: theme.text2, marginTop: space.sm, lineHeight: 22 }]}>
                      {issue.detail}
                    </Text>
                    <Text style={[type.meta, { color: color, marginTop: space.xs }]}>
                      {issue.suggestion}
                    </Text>
                    <IssueActions
                      issue={issue}
                      onRetry={retry}
                      onCopy={copyInfo}
                      retrying={refreshing}
                    />
                  </View>
                </View>
              );
            })
          )}

          {/* 开发者详情：默认收起，展开后才显示原始日志 */}
          <Pressable
            onPress={() => setDevOpen((v) => !v)}
            accessibilityRole="button"
            accessibilityLabel={devOpen ? '收起开发者详情' : '展开开发者详情'}
            accessibilityState={{ expanded: devOpen }}
            style={({ pressed }) => [
              styles.devToggle,
              {
                backgroundColor: pressed ? theme.surface2 : theme.surface,
                borderColor: theme.line,
              },
            ]}
          >
            <Ionicons name="code-slash-outline" size={18} color={theme.text3} />
            <View style={{ flex: 1, minWidth: 0 }}>
              <Text style={[type.body, { color: theme.text2, fontWeight: '600' }]}>开发者详情</Text>
              <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>
                仅在排查问题时查看，包含技术记录
              </Text>
            </View>
            <Ionicons
              name={devOpen ? 'chevron-up' : 'chevron-down'}
              size={18}
              color={theme.text3}
            />
          </Pressable>

          {devOpen ? (
            <View style={[styles.devCard, { backgroundColor: theme.surface, borderColor: theme.line }]}>
              <View style={styles.devHead}>
                <Text style={[type.meta, { color: theme.text2, fontWeight: '600', flex: 1, minWidth: 0 }]}>
                  原始运行记录 · {summary.developerEntries.length} 条
                </Text>
                <Pressable
                  onPress={copyInfo}
                  accessibilityRole="button"
                  accessibilityLabel="复制诊断信息"
                  style={({ pressed }) => [
                    styles.copyBtn,
                    {
                      backgroundColor: pressed ? theme.surface2 : theme.surface,
                      borderColor: theme.line,
                    },
                  ]}
                >
                  <Ionicons name="copy-outline" size={14} color={theme.accent} />
                  <Text style={[type.meta, { color: theme.accent, fontWeight: '600' }]}>
                    复制诊断信息
                  </Text>
                </Pressable>
              </View>
              <Text style={[type.meta, { color: theme.text3, lineHeight: 18 }]}>
                以下为原始技术记录，仅用于反馈排障；默认界面不会显示这些内容。
              </Text>
              <View style={[styles.devDivider, { backgroundColor: theme.line }]} />
              {summary.developerEntries.length === 0 ? (
                <Text style={[type.meta, { color: theme.text3 }]}>暂无运行记录</Text>
              ) : (
                summary.developerEntries.map((entry, idx) => (
                  <Text
                    key={`${entry.time}-${idx}`}
                    selectable
                    style={[
                      styles.devLine,
                      {
                        color: theme.text2,
                        borderBottomColor: theme.line,
                        fontFamily: Platform.select({ ios: 'Menlo', android: 'monospace' }),
                      },
                    ]}
                  >
                    {developerLine(entry)}
                  </Text>
                ))
              )}
            </View>
          ) : null}
        </ScrollView>
      )}
    </Screen>
  );
}

const styles = StyleSheet.create({
  body: { paddingHorizontal: space.lg, paddingTop: space.md, paddingBottom: 80 },
  card: {
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: space.lg,
    paddingVertical: space.md,
  },
  headlineRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    marginTop: space.xs,
  },
  dot: { width: 10, height: 10, borderRadius: radius.pill, flexShrink: 0 },
  divider: { height: StyleSheet.hairlineWidth, marginVertical: space.sm },
  metaRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    minHeight: 30,
    gap: space.sm,
  },
  copiedBar: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.xs,
    marginTop: space.sm,
    paddingHorizontal: space.md,
    paddingVertical: space.sm,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
  },
  section: { marginTop: space.lg, marginBottom: space.sm },
  emptyCard: {
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: space.lg,
    paddingVertical: space.xl,
    alignItems: 'center',
  },
  emptyIcon: {
    width: 44,
    height: 44,
    borderRadius: radius.pill,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: space.sm,
  },
  issueCard: {
    flexDirection: 'row',
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    overflow: 'hidden',
    marginBottom: space.sm,
  },
  issueBar: { width: 3 },
  issueBody: { flex: 1, minWidth: 0, padding: space.md },
  issueHead: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
  categoryPill: {
    borderRadius: radius.pill,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: space.sm,
    paddingVertical: 2,
    flexShrink: 0,
  },
  actions: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm, marginTop: space.md },
  actionBtn: {
    minHeight: 44,
    paddingHorizontal: space.md,
    borderRadius: 8,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  devToggle: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    minHeight: 56,
    marginTop: space.xl,
    paddingHorizontal: space.md,
    paddingVertical: space.sm,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
  },
  devCard: {
    marginTop: space.sm,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    padding: space.md,
  },
  devHead: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
  copyBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 4,
    minHeight: 36,
    paddingHorizontal: space.sm,
    borderRadius: 8,
    borderWidth: StyleSheet.hairlineWidth,
    flexShrink: 0,
  },
  devDivider: { height: StyleSheet.hairlineWidth, marginVertical: space.sm },
  devLine: {
    fontSize: 11,
    lineHeight: 17,
    paddingVertical: 6,
    borderBottomWidth: StyleSheet.hairlineWidth,
    flexShrink: 1,
    width: '100%',
  },
});