/**
 * 她的生活（/discover/life）：从「发现」进来的栈页，不是 Tab。
 *
 * 顶部角色切换器：每个所选 cid 独立加载 / 结算自己的世界（now / life / relations /
 * status / insights / memories），不同角色的状态互不混合；进入或切换角色时调该角色
 * settle，失败静默降级不崩。最近一次选择本机留存，下次进入默认回到上次看的角色；
 * 深链 `?cid=` 可指定初始角色。
 *
 * 情绪趋势 / 心理快照 / 记忆摘要均按所选 cid 独立请求（后端已支持 cid 维度）。
 *
 * 数据只读自 appApi；进入页面与回前台各结算一次离线事件（失败静默）。
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Alert,
  AppState,
  Platform,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import * as SecureStore from 'expo-secure-store';

import { getMemorySummary, getStatus, resetThread, settleWorld } from '../../api/appApi';
import { getEmotionTrend, getPsychSnapshot, type PsychSnapshot } from '../../api/insightApi';
import { EmptyState, ListRow, Screen, StatBar } from '../../components/ui';
import { Avatar } from '../../components/Avatar';
import { useAppNavigate } from '../../navigation/appNavigate';
import { useApp } from '../../store/appStore';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, serifFamily, shadow, space } from '../../theme/tokens';
import type { StatusCenter } from '../../shared/contracts';

import { categoryLine, type MemorySummary } from '../me';
import { normalizeTrend, type EmotionTrendPoint } from '../me/insightModel';

import NowView from './NowView';
import LifeView from './LifeView';
import RelationsView from './RelationsView';
import { PetPanel } from '../pet/PetPanel';

const K_LAST_CID = 'agf.world.last_cid';

function lsGet(key: string): string | null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage.getItem(key);
  } catch {
    return null;
  }
}

function lsSet(key: string, value: string): void {
  try {
    if (typeof localStorage !== 'undefined') localStorage.setItem(key, value);
  } catch {
    /* 隐私模式：静默 */
  }
}

async function readLastCid(): Promise<string | null> {
  if (Platform.OS === 'web') return lsGet(K_LAST_CID);
  try {
    return await SecureStore.getItemAsync(K_LAST_CID);
  } catch {
    return null;
  }
}

async function writeLastCid(cid: string): Promise<void> {
  if (Platform.OS === 'web') {
    lsSet(K_LAST_CID, cid);
    return;
  }
  try {
    await SecureStore.setItemAsync(K_LAST_CID, cid);
  } catch {
    /* 持久化失败不阻断本次流程 */
  }
}

export default function WorldScreen({
  onBack,
  initialCid,
}: {
  onBack?: () => void;
  initialCid?: string;
}) {
  const boot = useApp((s) => s.boot);
  const go = useAppNavigate();
  const { theme, type } = useTheme();
  const characters = boot?.characters ?? [];

  const [selectedCid, setSelectedCid] = useState('');
  const [status, setStatus] = useState<StatusCenter | null>(null);
  const [statusLoading, setStatusLoading] = useState(false);
  const [miniTrend, setMiniTrend] = useState<EmotionTrendPoint[]>([]);
  const [snapshot, setSnapshot] = useState<PsychSnapshot | null>(null);
  const [memSummary, setMemSummary] = useState<MemorySummary | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  const [petOpen, setPetOpen] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const toastTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const showToast = (message: string) => {
    setToast(message);
    if (toastTimer.current) clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(null), 1800);
  };

  // 初始角色：深链 ?cid= 优先，其次本机留存的上次选择，最后回当前选中角色。
  useEffect(() => {
    let alive = true;
    (async () => {
      const stored = await readLastCid();
      const preferred = initialCid || '';
      const fallback = boot?.active_character_id || characters[0]?.id || '';
      const next =
        characters.some((c) => c.id === preferred) && preferred
          ? preferred
          : characters.some((c) => c.id === stored) && stored
            ? stored
            : fallback;
      if (alive && next) setSelectedCid(next);
    })();
    return () => {
      alive = false;
    };
  }, [boot, characters, initialCid]);

  // 按所选 cid 拉取状态 / 心情 / 记忆摘要；失败静默，不打断已有阅读内容。
  const loadForCid = useCallback((cid: string) => {
    let alive = true;
    setStatusLoading(true);
    getStatus(cid)
      .then((res) => alive && setStatus(res))
      .catch(() => alive && setStatus(null))
      .finally(() => alive && setStatusLoading(false));
    getEmotionTrend(7, cid)
      .then((res) => alive && setMiniTrend(normalizeTrend(res.trend ?? [])))
      .catch(() => undefined);
    getPsychSnapshot(cid)
      .then((res) => alive && setSnapshot(res))
      .catch(() => undefined);
    getMemorySummary(cid)
      .then((res) => {
        if (!alive) return;
        setMemSummary({
          total: res.total ?? 0,
          byCategory: res.by_category ?? {},
          latest: (res.recent ?? []).slice(0, 3).map((r) => ({
            id: r.id,
            fact: r.text || '',
            category: r.category || '其他',
            created_at: 0,
            confidence: 0,
          })),
        });
      })
      .catch(() => alive && setMemSummary(null));
    return () => {
      alive = false;
    };
  }, []);

  // 进入 / 切换角色结算一次离线事件；回前台再结算一次。失败静默。
  useEffect(() => {
    if (!selectedCid) return;
    settleWorld(selectedCid).catch(() => undefined);
    const cancel = loadForCid(selectedCid);
    const subscription = AppState.addEventListener('change', (state) => {
      if (state === 'active') {
        settleWorld(selectedCid).catch(() => undefined);
        cancel();
        loadForCid(selectedCid);
      }
    });
    return () => {
      cancel();
      subscription.remove();
    };
  }, [selectedCid, loadForCid]);

  const selectChar = (id: string) => {
    if (!id || id === selectedCid) return;
    setSelectedCid(id);
    void writeLastCid(id);
  };

  const refresh = useCallback(() => {
    setRefreshing(true);
    setRefreshKey((n) => n + 1);
    if (selectedCid) loadForCid(selectedCid);
    // 三个子块的加载各自收尾，这里只负责把下拉圈收掉
    setTimeout(() => setRefreshing(false), 900);
  }, [selectedCid, loadForCid]);

  const onResetThread = () => {
    if (!selectedCid) return;
    Alert.alert('清空这段记忆', '清空后她会重新认识你，聊天记录还在。确定？', [
      { text: '取消', style: 'cancel' },
      {
        text: '清空',
        style: 'destructive',
        onPress: async () => {
          try {
            await resetThread(selectedCid);
            showToast('她重新认识你了，聊天记录还在');
            loadForCid(selectedCid);
          } catch (err) {
            Alert.alert('没清掉', err instanceof Error ? err.message : '再试一次。');
          }
        },
      },
    ]);
  };

  const header = (
    <View style={[styles.header, { borderBottomColor: theme.line }]}>
      {onBack ? (
        <Pressable
          onPress={onBack}
          hitSlop={space.sm}
          accessibilityRole="button"
          accessibilityLabel="返回"
          style={styles.backBtn}
        >
          <Ionicons name="chevron-back" size={22} color={theme.text} />
        </Pressable>
      ) : null}
      <View>
        <Text style={[type.h1, { color: theme.text }]}>她的生活</Text>
        <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>
          她不在你身边的时候，也在好好过
        </Text>
      </View>
    </View>
  );

  if (!boot || !selectedCid) {
    return (
      <Screen padded={false}>
        {header}
        {boot ? (
          <EmptyState title="还没有她" description="去「角色」里带一个她回来，她的生活才会开始" />
        ) : (
          <View style={styles.center}>
            <Text style={[type.meta, { color: theme.text3 }]}>正在打开她的今天…</Text>
          </View>
        )}
      </Screen>
    );
  }

  const me = characters.find((item) => item.id === selectedCid);
  const name = me?.name ?? '';

  return (
    <Screen padded={false}>
      {header}

      {/* 角色切换：每位角色独立加载自己的世界，互不混合 */}
      <ScrollView
        horizontal
        showsHorizontalScrollIndicator={false}
        contentContainerStyle={styles.switcherTrack}
      >
        {characters.map((c) => {
          const selected = c.id === selectedCid;
          const activated = Boolean(c.activated ?? c.chat_ready);
          const badge = selected ? '当前选中' : activated ? '已激活' : '未激活';
          return (
            <Pressable
              key={c.id}
              onPress={() => selectChar(c.id)}
              accessibilityRole="button"
              accessibilityState={{ selected }}
              style={[
                styles.charChip,
                selected
                  ? { backgroundColor: theme.accentSoft, borderColor: theme.accent, ...shadow('card') }
                  : { backgroundColor: theme.surface, borderColor: theme.line },
              ]}
            >
              <Avatar id={c.id} name={c.name} size={40} online={activated} />
              <View style={styles.charMeta}>
                <Text style={[type.body, styles.charName, { color: theme.text }]} numberOfLines={1}>
                  {c.name}
                </Text>
                <Text
                  style={[
                    type.meta,
                    styles.charBadge,
                    { color: selected || activated ? theme.accent : theme.text3 },
                  ]}
                  numberOfLines={1}
                >
                  {badge}
                </Text>
              </View>
            </Pressable>
          );
        })}
      </ScrollView>

      <ScrollView
        contentContainerStyle={styles.body}
        showsVerticalScrollIndicator={false}
        refreshControl={
          <RefreshControl refreshing={refreshing} onRefresh={refresh} tintColor={theme.accent} />
        }
      >
        <NowView
          cid={selectedCid}
          name={name}
          refreshKey={refreshKey}
          onOpenChat={() => go(`/chat/${selectedCid}`, () => go('messages'))}
        />

        <View>
          <SectionHeading title="今天" />
          <LifeView cid={selectedCid} inline refreshKey={refreshKey} />
        </View>

        <View>
          <SectionHeading title="她身边的人" />
          <RelationsView cid={selectedCid} inline refreshKey={refreshKey} />
        </View>

        <View>
          <SectionHeading title="她的状态" />
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            {statusLoading ? (
              <View style={styles.statusEmpty}>
                <Text style={[type.meta, { color: theme.text3 }]}>正在读取…</Text>
              </View>
            ) : !status ? (
              <View style={styles.statusEmpty}>
                <Text style={[type.meta, { color: theme.text3 }]}>暂时读不到</Text>
              </View>
            ) : (
              <>
                {/* 情绪 */}
                <View style={styles.statusBlock}>
                  <View style={styles.emotionHead}>
                    <Text style={[type.body, styles.emotionLabel, { color: theme.text }]}>
                      {status.emotion?.label || '情绪暂不可知'}
                    </Text>
                    {status.emotion?.energy ? (
                      <View style={[styles.miniChip, { backgroundColor: theme.accentSoft }]}>
                        <Text style={[type.meta, styles.miniChipText, { color: theme.accent }]}>
                          {status.emotion.energy}
                        </Text>
                      </View>
                    ) : null}
                  </View>
                  {status.emotion?.sentence ? (
                    <Text style={[type.meta, { color: theme.text2, marginTop: space.xs, lineHeight: 19 }]}>
                      {status.emotion.sentence}
                    </Text>
                  ) : null}
                </View>

                <View style={[styles.divider, { backgroundColor: theme.line }]} />

                {/* 亲密 */}
                {status.intimacy ? (
                  <View style={styles.statusBlock}>
                    <View style={styles.emotionHead}>
                      {status.intimacy.stage ? (
                        <View style={[styles.miniChip, { backgroundColor: theme.her }]}>
                          <Text style={[type.meta, styles.miniChipText, { color: theme.onHer }]}>
                            {status.intimacy.stage}
                          </Text>
                        </View>
                      ) : null}
                      <Text style={[type.meta, { color: theme.text3 }]} numberOfLines={1}>
                        {`相伴 ${status.intimacy.days_together} 天 · 聊天 ${status.intimacy.message_count} 条`}
                      </Text>
                    </View>
                  </View>
                ) : (
                  <View style={styles.statusBlock}>
                    <Text style={[type.meta, { color: theme.text3 }]}>亲密关系暂不可知</Text>
                  </View>
                )}

                <View style={[styles.divider, { backgroundColor: theme.line }]} />

                {/* 画像 / 记忆 / 主动消息：三格平铺 */}
                <View style={styles.tileGrid}>
                  <StatusTile
                    icon="book-outline"
                    label="记忆"
                    value={`${status.memory.total} 条`}
                  />
                  <StatusTile
                    icon="person-outline"
                    label="画像"
                    value={status.profile_filled ? '已填好' : '还没填'}
                  />
                  <StatusTile
                    icon="chatbubble-outline"
                    label="主动消息"
                    value={status.proactive.available ? '可用' : '暂不可用'}
                  />
                </View>
              </>
            )}
          </View>
        </View>

        <View>
          <SectionHeading title="心情趋势" />
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            {miniTrend.length > 0 ? (
              <View style={styles.miniChart}>
                {miniTrend.slice(-7).map((p) => {
                  const ratio = Math.max(0, Math.min(1, (p.value + 100) / 200));
                  const barColor = p.value >= 0 ? theme.accent : theme.danger;
                  return (
                    <View key={p.day} style={styles.miniCol}>
                      <View
                        style={[
                          styles.miniBar,
                          { height: Math.max(5, 44 * ratio), backgroundColor: barColor },
                        ]}
                      />
                      <Text style={[type.meta, styles.miniDay, { color: theme.text3 }]} numberOfLines={1}>
                        {p.day.slice(8, 10) || p.label}
                      </Text>
                    </View>
                  );
                })}
              </View>
            ) : null}
            {snapshot?.summary ? (
              <Text
                style={[
                  type.meta,
                  { color: theme.text2, paddingHorizontal: space.lg, paddingTop: miniTrend.length ? space.sm : space.md, lineHeight: 19 },
                ]}
                numberOfLines={2}
              >
                {snapshot.summary}
              </Text>
            ) : null}
            {snapshot?.traits && snapshot.traits.length > 0 ? (
              <View style={styles.traitList}>
                {snapshot.traits.map((trait) => (
                  <StatBar key={trait.key} label={trait.label} value={trait.value} />
                ))}
              </View>
            ) : null}
            <View style={[styles.divider, { backgroundColor: theme.line }]} />
            <ListRow
              icon={<Ionicons name="pulse-outline" size={20} color={theme.accent} />}
              title="情绪与心理"
              chevron
              onPress={() => go('/me/insights', () => undefined)}
            />
            <View style={[styles.divider, { backgroundColor: theme.line }]} />
            <ListRow
              icon={<Ionicons name="ribbon-outline" size={20} color={theme.accent} />}
              title="成就墙"
              chevron
              onPress={() => go('/me/achievements', () => undefined)}
            />
            <View style={[styles.divider, { backgroundColor: theme.line }]} />
            <ListRow
              icon={<Ionicons name="book-outline" size={20} color={theme.accent} />}
              title="日记"
              chevron
              onPress={() => go('/me/diary', () => undefined)}
            />
          </View>
        </View>

        <View>
          <SectionHeading title="她记得的" />
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            {!memSummary || memSummary.latest.length === 0 ? (
              <View style={styles.statusEmpty}>
                <Text style={[type.meta, { color: theme.text3 }]}>她还在认识你。</Text>
              </View>
            ) : (
              <>
                <View style={styles.memoryHead}>
                  <Text style={[type.meta, { color: theme.text3 }]}>共 {memSummary.total} 条</Text>
                  <Text style={[type.meta, { color: theme.text3 }]} numberOfLines={1}>
                    {categoryLine(memSummary)}
                  </Text>
                </View>
                {memSummary.latest.map((memory, index) => (
                  <View key={memory.id}>
                    {index > 0 ? <View style={[styles.divider, { backgroundColor: theme.line }]} /> : null}
                    <View style={styles.memoryRow}>
                      <View style={[styles.memoryDot, { backgroundColor: theme.her }]} />
                      <View style={{ flex: 1 }}>
                        <Text style={[type.body, { color: theme.text, lineHeight: 22 }]} numberOfLines={2}>
                          {memory.fact}
                        </Text>
                        <View style={styles.memoryMeta}>
                          <Text style={[type.meta, { color: theme.text3 }]}>{memory.category || '其他'}</Text>
                          {memory.created_at ? (
                            <Text style={[type.meta, { color: theme.text3 }]}>
                              {`${new Date(memory.created_at * 1000).getMonth() + 1}月${new Date(memory.created_at * 1000).getDate()}日`}
                            </Text>
                          ) : null}
                        </View>
                      </View>
                    </View>
                  </View>
                ))}
              </>
            )}
            <View style={[styles.divider, { backgroundColor: theme.line }]} />
            <ListRow
              icon={<Ionicons name="bookmark-outline" size={20} color={theme.accent} />}
              title="查看完整记忆库"
              subtitle="她记得的事实与情景"
              chevron
              onPress={() => go('/settings/memories', () => undefined)}
            />
          </View>
        </View>

        <View>
          <SectionHeading title="创作与设定" />
          <ListRow
            icon={<Ionicons name="git-branch-outline" size={20} color={theme.accent} />}
            title="剧情线编辑器"
            subtitle="章节、节点与走向分支"
            chevron
            onPress={() => go('/world/storyline', () => undefined)}
          />
          <ListRow
            icon={<Ionicons name="book-outline" size={20} color={theme.accent} />}
            title="世界书"
            subtitle="背景、关系与规矩设定"
            chevron
            onPress={() => go('/world/bible', () => undefined)}
          />
          <ListRow
            icon={<Ionicons name="gift-outline" size={20} color={theme.accent} />}
            title="桌面宠物"
            subtitle="让她以小形象留在页面旁边"
            chevron
            onPress={() => setPetOpen(true)}
          />
          <ListRow
            icon={<Ionicons name="refresh-outline" size={20} color={theme.danger} />}
            title="清空这段记忆"
            subtitle="清空后她会重新认识你，聊天记录还在"
            onPress={onResetThread}
          />
        </View>
      </ScrollView>

      <PetPanel visible={petOpen} onClose={() => setPetOpen(false)} cid={selectedCid} name={name} />

      {toast ? (
        <View style={[styles.toast, { backgroundColor: theme.text }]}>
          <Text style={[type.meta, { color: theme.bg }]}>{toast}</Text>
        </View>
      ) : null}
    </Screen>
  );
}

/** 连续页里的段落标题：一个字标 + 一条细线，不用 Tab、不用底色块。 */
function SectionHeading({ title }: { title: string }) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.sectionRow}>
      <Text style={[styles.sectionTitle, type.meta, { color: theme.text3 }]}>{title}</Text>
      <View style={[styles.sectionLine, { backgroundColor: theme.line }]} />
    </View>
  );
}

/** 状态三格之一：图标 + 标签 + 当前值。 */
function StatusTile({ icon, label, value }: { icon: string; label: string; value: string }) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.tile}>
      <Ionicons name={icon as never} size={18} color={theme.her} />
      <Text style={[type.meta, { color: theme.text3 }]} numberOfLines={1}>
        {label}
      </Text>
      <Text style={[type.body, { color: theme.text, fontSize: 15 }]} numberOfLines={1}>
        {value}
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  header: {
    paddingHorizontal: space.xl,
    paddingTop: space.lg,
    paddingBottom: space.md,
    flexDirection: 'row',
    alignItems: 'flex-end',
    gap: space.sm,
  },
  backBtn: { width: 32, height: 32, alignItems: 'flex-start', justifyContent: 'center' },
  body: { paddingBottom: 140, gap: space.xl },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  switcherTrack: { paddingHorizontal: space.lg, paddingVertical: space.md, gap: space.sm },
  charChip: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    padding: space.sm,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    minWidth: 136,
  },
  charMeta: { flex: 1, minWidth: 0, gap: 2 },
  charName: { fontSize: 15, fontWeight: '600', fontFamily: serifFamily, letterSpacing: 0.4 },
  charBadge: { fontSize: 11 },
  sectionRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    paddingHorizontal: space.xl,
    marginBottom: space.sm,
  },
  sectionTitle: { letterSpacing: 0.6 },
  sectionLine: { flex: 1, height: StyleSheet.hairlineWidth },
  card: { width: '100%', overflow: 'hidden' },
  statusEmpty: { flexDirection: 'row', alignItems: 'center', gap: space.md, padding: space.lg },
  divider: { height: StyleSheet.hairlineWidth, marginLeft: space.lg },
  statusBlock: { paddingHorizontal: space.lg, paddingVertical: space.md, gap: space.xs },
  emotionHead: { flexDirection: 'row', alignItems: 'center', gap: space.sm, flexWrap: 'wrap' },
  emotionLabel: { fontSize: 16, fontWeight: '600' },
  miniChip: {
    height: 24,
    paddingHorizontal: space.md,
    borderRadius: radius.pill,
    alignItems: 'center',
    justifyContent: 'center',
  },
  miniChipText: { fontSize: 12, lineHeight: 16, fontWeight: '500' },
  tileGrid: { flexDirection: 'row', padding: space.lg, gap: space.md },
  tile: { flex: 1, gap: 4, alignItems: 'flex-start' },
  miniChart: { flexDirection: 'row', alignItems: 'flex-end', gap: 6, paddingHorizontal: space.lg, paddingTop: space.md },
  miniCol: { flex: 1, alignItems: 'center', gap: 5 },
  miniBar: { width: '70%', borderRadius: radius.sm },
  miniDay: { fontSize: 10, lineHeight: 13 },
  traitList: { gap: space.md, paddingHorizontal: space.lg, paddingTop: space.md },
  memoryHead: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: space.md,
    paddingHorizontal: space.lg,
    paddingTop: space.md,
    paddingBottom: space.xs,
  },
  memoryRow: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    gap: 10,
    paddingHorizontal: space.lg,
    paddingVertical: 13,
  },
  memoryDot: { width: 5, height: 5, borderRadius: 3, marginTop: 9 },
  memoryMeta: { flexDirection: 'row', alignItems: 'center', gap: space.md, marginTop: space.xs },
  toast: {
    position: 'absolute',
    bottom: space.huge,
    alignSelf: 'center',
    paddingHorizontal: 14,
    paddingVertical: 8,
    borderRadius: radius.pill,
  },
});
