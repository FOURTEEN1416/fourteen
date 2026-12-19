/**
 * 数据导出（1.8.0，P0-1）：清单真实 count + 聊天记录分页累积。
 *
 * - GET /account/export            → {sections:[{key,name,count}], session_keys, generated_at}
 * - GET /account/export/chat?session_key=&cursor=&limit=  翻页加载，逐批追加，不覆盖已有条目。
 */

import React, { useCallback, useEffect, useState } from 'react';
import {
  ActivityIndicator,
  Pressable,
  RefreshControl,
  ScrollView,
  Share,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { File, Paths } from 'expo-file-system';
import { Ionicons } from '@expo/vector-icons';

import {
  accumulateChats,
  getExportChats,
  getExportManifest,
  type ExportChatItem,
  type ExportManifest,
} from '../../api/accountApi';
import {
  accountExportFileName,
  buildAccountExportJson,
  buildAccountExportMarkdown,
  collectAllChatPages,
  type AccountExportSessions,
} from '../../lib/exportFile';
import { AppBar, EmptyState, ErrorState, Loading, Screen } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

const PAGE_SIZE = 30;

function formatAt(at: number | string | null): string {
  if (at === null || at === undefined || at === '') return '';
  const ts = typeof at === 'number' ? (at < 1e12 ? at * 1000 : at) : Date.parse(String(at));
  if (Number.isNaN(ts)) return '';
  const date = new Date(ts);
  const pad = (n: number) => (n < 10 ? `0${n}` : String(n));
  return `${date.getFullYear()}/${pad(date.getMonth() + 1)}/${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function roleLabel(role: string): string {
  return role === 'user' ? '我' : '她';
}

export default function DataExportScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const [manifest, setManifest] = useState<ExportManifest | null>(null);
  const [sessionKeys, setSessionKeys] = useState<string[]>([]);
  const [activeSession, setActiveSession] = useState('');
  const [chats, setChats] = useState<ExportChatItem[]>([]);
  const [cursor, setCursor] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(true);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);

  const loadManifest = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await getExportManifest();
      setManifest(res);
      const keys = res.session_keys ?? [];
      setSessionKeys(keys);
      setActiveSession(keys[0] ?? '');
    } catch (err) {
      setError(err instanceof Error ? err.message : '没接上，再试一次');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  const loadChats = useCallback(
    async (sessionKey: string, opts: { reset?: boolean } = {}) => {
      if (!sessionKey) {
        setChats([]);
        setHasMore(false);
        return;
      }
      if (opts.reset) setLoading(true);
      try {
        const res = await getExportChats(sessionKey, opts.reset ? null : cursor, PAGE_SIZE);
        const items = res.messages ?? [];
        setChats((prev) => (opts.reset ? items : accumulateChats(prev, items)));
        setCursor(res.next_cursor ?? null);
        setHasMore(Boolean(res.next_cursor));
      } catch (err) {
        setError(err instanceof Error ? err.message : '聊天记录没接上，再试一次');
      } finally {
        if (opts.reset) setLoading(false);
      }
    },
    [cursor],
  );

  useEffect(() => {
    void loadManifest();
  }, [loadManifest]);

  useEffect(() => {
    if (activeSession) void loadChats(activeSession, { reset: true });
  }, [activeSession, loadChats]);

  const loadMore = useCallback(async () => {
    if (!hasMore || loadingMore || !activeSession) return;
    setLoadingMore(true);
    try {
      const res = await getExportChats(activeSession, cursor, PAGE_SIZE);
      setChats((prev) => accumulateChats(prev, res.messages ?? []));
      setCursor(res.next_cursor ?? null);
      setHasMore(Boolean(res.next_cursor));
    } catch (err) {
      setError(err instanceof Error ? err.message : '翻页没接上，再试一次');
    } finally {
      setLoadingMore(false);
    }
  }, [activeSession, cursor, hasMore, loadingMore]);

  /** 拉全量清单 + 各会话全部分页，生成文件并拉起系统分享。 */
  const doExportFile = async (format: 'md' | 'json') => {
    setExporting(true);
    setExportError(null);
    try {
      const manifest = await getExportManifest();
      const sessions: AccountExportSessions = {};
      for (const key of manifest.session_keys ?? []) {
        sessions[key] = await collectAllChatPages(
          (sessionKey, cursor) => getExportChats(sessionKey, cursor, PAGE_SIZE),
          key,
        );
      }
      const content =
        format === 'json'
          ? buildAccountExportJson({ manifest, sessions })
          : buildAccountExportMarkdown({ manifest, sessions });
      const fileName = accountExportFileName(format);
      const file = new File(Paths.cache, fileName);
      await file.write(content);
      await Share.share({ title: fileName, message: '账号数据导出', url: file.uri });
    } catch (err) {
      setExportError(err instanceof Error ? err.message : '导出没成功，再试一次');
    } finally {
      setExporting(false);
    }
  };

  const totalCount = manifest?.sections.reduce((sum, s) => sum + (s.count || 0), 0) ?? 0;

  return (
    <Screen padded={false}>
      <AppBar
        title="数据导出"
        subtitle={manifest ? `共 ${totalCount} 条` : undefined}
        onBack={onBack}
      />
      {loading ? (
        <Loading label="正在汇总你的数据" />
      ) : error ? (
        <ErrorState message={error} onRetry={() => void loadManifest()} />
      ) : (
        <ScrollView
          contentContainerStyle={styles.body}
          showsVerticalScrollIndicator={false}
          refreshControl={
            <RefreshControl
              refreshing={refreshing}
              onRefresh={() => {
                setRefreshing(true);
                void loadManifest();
              }}
              colors={[theme.accent]}
              tintColor={theme.accent}
            />
          }
        >
          <Text style={[styles.section, type.meta, { color: theme.text3 }]}>导出清单</Text>
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            {(manifest?.sections ?? []).map((section, idx) => (
              <View key={section.key} style={styles.row}>
                {idx > 0 ? <Divider /> : null}
                <Text style={[type.body, { color: theme.text, fontSize: 16, flex: 1 }]}>{section.name}</Text>
                <Text style={[type.meta, { color: theme.text2 }]}>{section.count} 条</Text>
              </View>
            ))}
            {(!manifest?.sections || manifest.sections.length === 0) ? (
              <Text style={[type.meta, { color: theme.text3, padding: space.lg }]}>暂时没有可导出的数据</Text>
            ) : null}
          </View>

          <Text style={[styles.section, type.meta, { color: theme.text3 }]}>导出为文件</Text>
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <Pressable
              onPress={() => void doExportFile('md')}
              disabled={exporting}
              accessibilityRole="button"
              accessibilityLabel="导出为 Markdown 文件并分享"
              accessibilityState={{ disabled: exporting }}
              style={styles.fileRow}
            >
              <Ionicons name="document-text-outline" size={20} color={theme.text2} />
              <View style={{ flex: 1, minWidth: 0 }}>
                <Text style={[type.body, { color: theme.text }]}>Markdown 文件</Text>
                <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]} numberOfLines={1}>
                  清单 + 聊天记录，生成后分享
                </Text>
              </View>
              {exporting ? (
                <ActivityIndicator color={theme.accent} />
              ) : (
                <Ionicons name="share-outline" size={18} color={theme.text3} />
              )}
            </Pressable>
            <Divider />
            <Pressable
              onPress={() => void doExportFile('json')}
              disabled={exporting}
              accessibilityRole="button"
              accessibilityLabel="导出为 JSON 文件并分享"
              accessibilityState={{ disabled: exporting }}
              style={styles.fileRow}
            >
              <Ionicons name="code-outline" size={20} color={theme.text2} />
              <View style={{ flex: 1, minWidth: 0 }}>
                <Text style={[type.body, { color: theme.text }]}>JSON 文件</Text>
                <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]} numberOfLines={1}>
                  原始结构数据，便于备份与迁移
                </Text>
              </View>
              {exporting ? (
                <ActivityIndicator color={theme.accent} />
              ) : (
                <Ionicons name="share-outline" size={18} color={theme.text3} />
              )}
            </Pressable>
            {exportError ? (
              <Text style={[type.meta, { color: theme.danger, padding: space.lg }]}>{exportError}</Text>
            ) : null}
          </View>

          {sessionKeys.length > 1 ? (
            <>
              <Text style={[styles.section, type.meta, { color: theme.text3 }]}>会话</Text>
              <ScrollView horizontal showsHorizontalScrollIndicator={false} style={styles.chipScroll}>
                <View style={styles.chipRow}>
                  {sessionKeys.map((key, idx) => {
                    const active = key === activeSession;
                    return (
                      <Pressable
                        key={key}
                        onPress={() => setActiveSession(key)}
                        accessibilityRole="button"
                        accessibilityState={{ selected: active }}
                        accessibilityLabel={`会话 ${idx + 1}`}
                        style={[
                          styles.chip,
                          {
                            backgroundColor: active ? theme.accentSoft : theme.surface2,
                            borderColor: active ? theme.accent : theme.line,
                          },
                        ]}
                      >
                        <Text style={[type.meta, { color: active ? theme.accent : theme.text2 }]}>
                          会话 {idx + 1}
                        </Text>
                      </Pressable>
                    );
                  })}
                </View>
              </ScrollView>
            </>
          ) : null}

          <Text style={[styles.section, type.meta, { color: theme.text3 }]}>聊天记录</Text>
          {chats.length === 0 ? (
            <EmptyState
              title="还没有聊天记录"
              description="你和她聊过的内容会在这里按时间列出"
              icon={<Ionicons name="chatbubble-outline" size={22} color={theme.her} />}
            />
          ) : (
            <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
              {chats.map((item, idx) => (
                <View key={item.message_id || `${idx}`}>
                  {idx > 0 ? <Divider /> : null}
                  <View style={styles.chatRow}>
                    <Text style={[type.meta, { color: theme.text3 }]} numberOfLines={1}>
                      {roleLabel(item.role)}
                      {formatAt(item.created_at) ? ` · ${formatAt(item.created_at)}` : ''}
                    </Text>
                    <Text style={[type.body, { color: theme.text, marginTop: 4 }]}>{item.content}</Text>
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
              accessibilityLabel="加载更多聊天记录"
              accessibilityState={{ disabled: loadingMore }}
            >
              {loadingMore ? (
                <ActivityIndicator color={theme.accent} />
              ) : (
                <Text style={[type.meta, { color: theme.accent, fontWeight: '600' }]}>加载更多</Text>
              )}
            </Pressable>
          ) : chats.length > 0 ? (
            <Text style={[type.meta, { color: theme.text3, textAlign: 'center', marginTop: space.md }]}>
              已经到底了
            </Text>
          ) : null}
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
  section: { marginTop: space.lg, marginBottom: space.sm, paddingHorizontal: space.xs, letterSpacing: 0.2 },
  card: { borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, overflow: 'hidden' },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    minHeight: 50,
    paddingHorizontal: space.lg,
    paddingVertical: 10,
  },
  divider: { height: StyleSheet.hairlineWidth, marginLeft: space.lg },
  chipScroll: { marginBottom: space.sm },
  chipRow: { flexDirection: 'row', gap: space.sm, paddingHorizontal: space.xs },
  chip: {
    paddingHorizontal: space.md,
    height: 30,
    borderRadius: radius.button,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  chatRow: { paddingHorizontal: space.lg, paddingVertical: space.md },
  fileRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    paddingHorizontal: space.lg,
    paddingVertical: 14,
  },
  moreBtn: {
    height: 44,
    alignItems: 'center',
    justifyContent: 'center',
    marginTop: space.md,
  },
});
