/**
 * 通知中心（1.8.0，P1-7 / P2-3）：公告 + 通知流 + 未读角标 + 免打扰设置。
 *
 * - GET  /notices                       公告列表
 * - POST /notices/{id}/read             单条公告已读
 * - GET  /notifications?cursor=&limit=   通知流（首屏 30 条）
 * - GET  /notifications/unread           → {total, by_kind}
 * - POST /notifications/read            {ids:[]} → {marked}
 * - GET/PUT /notifications/prefs        {prefs:{dnd_enabled,dnd_start,dnd_end,badge_enabled}}
 */

import React, { useCallback, useEffect, useState } from 'react';
import {
  ActivityIndicator,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Switch,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import {
  getNotifPrefs,
  getUnreadSummary,
  listNotices,
  listNotifications,
  markNoticeRead,
  markNotificationsRead,
  putNotifPrefs,
  unreadTotal,
  type AppNotification,
  type NoticeItem,
  type NotifPrefs,
  type UnreadSummary,
} from '../../api/noticeApi';
import { AppBar, Badge, EmptyState, ErrorState, Loading, Screen } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

const PAGE_SIZE = 30;

function formatAt(at: number | string | null | undefined): string {
  if (at === null || at === undefined || at === '') return '';
  const ts = typeof at === 'number' ? (at < 1e12 ? at * 1000 : at) : Date.parse(String(at));
  if (Number.isNaN(ts)) return '';
  const date = new Date(ts);
  const pad = (n: number) => (n < 10 ? `0${n}` : String(n));
  return `${date.getMonth() + 1}/${date.getDate()} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

type Tab = 'notices' | 'messages';

export default function NoticeCenterScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const [tab, setTab] = useState<Tab>('notices');
  const [notices, setNotices] = useState<NoticeItem[]>([]);
  const [messages, setMessages] = useState<AppNotification[]>([]);
  const [unread, setUnread] = useState<UnreadSummary | null>(null);
  const [prefs, setPrefs] = useState<NotifPrefs | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [cursor, setCursor] = useState<number | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [savingPrefs, setSavingPrefs] = useState(false);

  const loadUnread = useCallback(async () => {
    try {
      const res = await getUnreadSummary();
      setUnread(res);
    } catch {
      // 角标非关键路径，失败不打断浏览
    }
  }, []);

  const loadPrefs = useCallback(async () => {
    try {
      const res = await getNotifPrefs();
      setPrefs(res.prefs);
    } catch {
      // 偏好读取失败时用默认值占位
    }
  }, []);

  const loadNotices = useCallback(async () => {
    const res = await listNotices();
    setNotices(res.items ?? []);
  }, []);

  const loadMessages = useCallback(async (reset: boolean) => {
    const res = await listNotifications(reset ? null : cursor, PAGE_SIZE);
    setMessages((prev) => (reset ? res.items ?? [] : [...prev, ...(res.items ?? [])]));
    setCursor(res.next_cursor ?? null);
    setHasMore(Boolean(res.next_cursor));
  }, [cursor]);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      await Promise.all([loadNotices(), loadMessages(true), loadUnread(), loadPrefs()]);
    } catch (err) {
      setError(err instanceof Error ? err.message : '通知没接上，再试一次');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [loadNotices, loadMessages, loadUnread, loadPrefs]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const loadMore = useCallback(async () => {
    if (!hasMore || loadingMore) return;
    setLoadingMore(true);
    try {
      await loadMessages(false);
    } finally {
      setLoadingMore(false);
    }
  }, [hasMore, loadingMore, loadMessages]);

  const tapNotice = async (item: NoticeItem) => {
    if (!item.read) {
      setNotices((prev) => prev.map((n) => (n.id === item.id ? { ...n, read: true } : n)));
      try {
        await markNoticeRead(item.id);
        await loadUnread();
      } catch {
        // 已读回执失败不回滚展示
      }
    }
  };

  const markAllMessagesRead = async () => {
    const ids = messages.filter((m) => !m.read).map((m) => m.id);
    if (ids.length === 0) return;
    setMessages((prev) => prev.map((m) => ({ ...m, read: true })));
    try {
      await markNotificationsRead(ids);
      await loadUnread();
    } catch {
      // 同上，不回滚
    }
  };

  const patchPrefs = async (patch: Partial<NotifPrefs>) => {
    setSavingPrefs(true);
    setPrefs((prev) => (prev ? { ...prev, ...patch } : prev));
    try {
      const res = await putNotifPrefs(patch);
      setPrefs(res.prefs);
    } catch (err) {
      setError(err instanceof Error ? err.message : '偏好没保存上');
    } finally {
      setSavingPrefs(false);
    }
  };

  const unreadCount = unread ? unreadTotal(unread) : 0;

  return (
    <Screen padded={false}>
      <AppBar
        title="通知中心"
        onBack={onBack}
        right={
          unreadCount > 0 ? (
            <Badge count={unreadCount} style={{ marginRight: space.sm }} />
          ) : undefined
        }
      />
      {loading ? (
        <Loading label="正在拉取通知" />
      ) : error ? (
        <ErrorState message={error} onRetry={() => void loadAll()} />
      ) : (
        <ScrollView
          contentContainerStyle={styles.body}
          showsVerticalScrollIndicator={false}
          refreshControl={
            <RefreshControl
              refreshing={refreshing}
              onRefresh={() => {
                setRefreshing(true);
                void loadAll();
              }}
              colors={[theme.accent]}
              tintColor={theme.accent}
            />
          }
        >
          <View style={styles.tabs}>
            {([
              { key: 'notices' as Tab, label: '公告' },
              { key: 'messages' as Tab, label: '消息' },
            ]).map((t) => {
              const active = tab === t.key;
              return (
                <Pressable
                  key={t.key}
                  onPress={() => setTab(t.key)}
                  accessibilityRole="tab"
                  accessibilityState={{ selected: active }}
                  accessibilityLabel={t.label}
                  style={[
                    styles.tab,
                    {
                      backgroundColor: active ? theme.accentSoft : theme.surface2,
                      borderColor: active ? theme.accent : theme.line,
                    },
                  ]}
                >
                  <Text style={[type.meta, { color: active ? theme.accent : theme.text2 }]}>{t.label}</Text>
                </Pressable>
              );
            })}
          </View>

          {tab === 'notices' ? (
            notices.length === 0 ? (
              <EmptyState title="暂无公告" description="有新公告时会出现在这里" />
            ) : (
              <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
                {notices.map((item, idx) => (
                  <View key={item.id}>
                    {idx > 0 ? <Divider /> : null}
                    <Pressable
                      onPress={() => void tapNotice(item)}
                      accessibilityRole="button"
                      accessibilityLabel={`公告 ${item.title}`}
                      style={styles.row}
                    >
                      <View style={{ flex: 1 }}>
                        <View style={styles.head}>
                          {!item.read ? (
                            <View style={[styles.dot, { backgroundColor: theme.danger }]} />
                          ) : null}
                          <Text style={[type.body, { color: theme.text, fontWeight: item.read ? '400' : '600' }]}>
                            {item.title}
                          </Text>
                        </View>
                        {item.body ? (
                          <Text style={[type.meta, { color: theme.text2, marginTop: 2 }]} numberOfLines={3}>
                            {item.body}
                          </Text>
                        ) : null}
                        {item.created_at ? (
                          <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>
                            {formatAt(item.created_at)}
                          </Text>
                        ) : null}
                      </View>
                    </Pressable>
                  </View>
                ))}
              </View>
            )
          ) : (
            <>
              {messages.length === 0 ? (
                <EmptyState title="暂无消息" description="系统提醒、剧情消息会汇总在这里" />
              ) : (
                <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
                  {messages.map((item, idx) => (
                    <View key={item.id}>
                      {idx > 0 ? <Divider /> : null}
                      <View style={styles.row}>
                        <View style={{ flex: 1 }}>
                          <View style={styles.head}>
                            {!item.read ? (
                              <View style={[styles.dot, { backgroundColor: theme.danger }]} />
                            ) : null}
                            <Text style={[type.body, { color: theme.text, fontWeight: item.read ? '400' : '600' }]}>
                              {item.title}
                            </Text>
                            <Text style={[type.meta, { color: theme.text3, marginLeft: 'auto' }]}>
                              {formatAt(item.created_at)}
                            </Text>
                          </View>
                          {item.body ? (
                            <Text style={[type.meta, { color: theme.text2, marginTop: 2 }]} numberOfLines={3}>
                              {item.body}
                            </Text>
                          ) : null}
                        </View>
                      </View>
                    </View>
                  ))}
                </View>
              )}
              {hasMore ? (
                <Pressable
                  onPress={() => void loadMore()}
                  disabled={loadingMore}
                  style={styles.moreBtn}
                  accessibilityRole="button"
                  accessibilityLabel="加载更多消息"
                  accessibilityState={{ disabled: loadingMore }}
                >
                  {loadingMore ? (
                    <ActivityIndicator color={theme.accent} />
                  ) : (
                    <Text style={[type.meta, { color: theme.accent, fontWeight: '600' }]}>加载更多</Text>
                  )}
                </Pressable>
              ) : null}
              {messages.some((m) => !m.read) ? (
                <Pressable
                  onPress={() => void markAllMessagesRead()}
                  style={[styles.outlineBtn, { borderColor: theme.line, backgroundColor: theme.surface2 }]}
                  accessibilityRole="button"
                  accessibilityLabel="全部标记为已读"
                >
                  <Ionicons name="checkmark-done-outline" size={15} color={theme.accent} style={{ marginRight: space.xs }} />
                  <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>全部已读</Text>
                </Pressable>
              ) : null}
            </>
          )}

          <Text style={[styles.section, type.meta, { color: theme.text3 }]}>免打扰与角标</Text>
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <View style={styles.switchRow}>
              <View style={{ flex: 1 }}>
                <Text style={[type.body, { color: theme.text }]}>免打扰</Text>
                <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>
                  时间段内不推送提醒
                </Text>
              </View>
              <Switch
                value={prefs?.dnd_enabled ?? false}
                onValueChange={(v) => void patchPrefs({ dnd_enabled: v })}
                disabled={savingPrefs}
                accessibilityLabel="免打扰开关"
                trackColor={{ true: theme.accent, false: theme.line }}
                thumbColor={theme.surface}
              />
            </View>
            <Divider />
            <View style={styles.timeRow}>
              <View style={styles.timeGroup}>
                <Text style={[type.meta, { color: theme.text2 }]}>开始时间</Text>
                <TextInput
                  value={prefs?.dnd_start ?? ''}
                  onChangeText={(v) => setPrefs((prev) => (prev ? { ...prev, dnd_start: v } : prev))}
                  onBlur={() => void patchPrefs({ dnd_start: prefs?.dnd_start ?? '' })}
                  placeholder="22:00"
                  placeholderTextColor={theme.text3}
                  autoCapitalize="none"
                  style={[styles.timeInput, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
                  accessibilityLabel="免打扰开始时间"
                />
              </View>
              <Text style={[type.meta, { color: theme.text2, flexShrink: 0 }]}>至</Text>
              <View style={styles.timeGroup}>
                <Text style={[type.meta, { color: theme.text2 }]}>结束时间</Text>
                <TextInput
                  value={prefs?.dnd_end ?? ''}
                  onChangeText={(v) => setPrefs((prev) => (prev ? { ...prev, dnd_end: v } : prev))}
                  onBlur={() => void patchPrefs({ dnd_end: prefs?.dnd_end ?? '' })}
                  placeholder="08:00"
                  placeholderTextColor={theme.text3}
                  autoCapitalize="none"
                  style={[styles.timeInput, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
                  accessibilityLabel="免打扰结束时间"
                />
              </View>
            </View>
            <Divider />
            <View style={styles.switchRow}>
              <View style={{ flex: 1 }}>
                <Text style={[type.body, { color: theme.text }]}>角标提醒</Text>
                <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>
                  未读数量在入口处显示
                </Text>
              </View>
              <Switch
                value={prefs?.badge_enabled ?? true}
                onValueChange={(v) => void patchPrefs({ badge_enabled: v })}
                disabled={savingPrefs}
                accessibilityLabel="角标提醒开关"
                trackColor={{ true: theme.accent, false: theme.line }}
                thumbColor={theme.surface}
              />
            </View>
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
  body: { paddingHorizontal: space.lg, paddingTop: space.md, paddingBottom: 80 },
  tabs: { flexDirection: 'row', gap: space.sm, marginBottom: space.md },
  tab: {
    paddingHorizontal: space.md,
    height: 32,
    borderRadius: radius.button,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  card: { borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, overflow: 'hidden' },
  row: { paddingHorizontal: space.lg, paddingVertical: space.md },
  head: { flexDirection: 'row', alignItems: 'center', gap: space.xs },
  dot: { width: 7, height: 7, borderRadius: 4 },
  divider: { height: StyleSheet.hairlineWidth, marginLeft: space.lg },
  section: { marginTop: space.lg, marginBottom: space.sm, paddingHorizontal: space.xs },
  switchRow: {
    flexDirection: 'row',
    alignItems: 'center',
    minHeight: 56,
    paddingHorizontal: space.lg,
    gap: space.sm,
  },
  timeRow: {
    flexDirection: 'row',
    alignItems: 'center',
    minHeight: 56,
    paddingHorizontal: space.lg,
    gap: space.sm,
  },
  timeGroup: { flex: 1, gap: space.xs, alignItems: 'stretch' },
  timeInput: {
    borderRadius: radius.input ?? 8,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 10,
    paddingVertical: 8,
    fontSize: 16,
    minHeight: 44,
    textAlign: 'center',
  },
  moreBtn: { height: 44, alignItems: 'center', justifyContent: 'center', marginTop: space.md },
  outlineBtn: {
    height: 44,
    borderRadius: radius.button,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: StyleSheet.hairlineWidth,
    marginTop: space.md,
  },
});
