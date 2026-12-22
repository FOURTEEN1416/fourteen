/**
 * 「我」页：用户自身画像 / 连接排障 / 设置 / 关于。
 *
 * 红线：
 * - 不出现登录名/邮箱/编号这类技术标识；只显示「你」；
 * - 没有二维码、没有管理员入口、不出现「无权限」；
 * - 版本号连点 7 次显示连接信息。
 *
 * 角色向内容（状态中心、心情趋势、记忆完整编辑/筛选、成就墙、日记、情绪与心理）
 * 已迁到世界页；本页只留一条紧凑的记忆摘要入口，完整记忆库在 /settings/memories。
 *
 * 数据链：
 * - 画像：`getProfile` 读取；编辑在 `/me/profile` 独立页。
 * - 记忆摘要：`getMemories(cid, 20)`，本地按类别计数 + 取最近 3 条预览，不做分页/编辑/删除。
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Image,
  Modal,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import Constants from 'expo-constants';
import { useFocusEffect } from '@react-navigation/native';

import { getMemories, getProfile } from '../../api/appApi';
import { getBaseUrl, refreshBaseUrl } from '../../api/client';
import { getSavedApiBase, isValidApiBase, setApiBase } from '../../api/base';
import { ME_AVATAR } from '../../lib/meAvatar';
import { useAppNavigate } from '../../navigation/appNavigate';
import { Divider, Screen } from '../../components/ui';
import { useApp } from '../../store/appStore';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, serifFamily, space } from '../../theme/tokens';
import type { AppMemory, UserProfile } from '../../shared/contracts';

const APP_VERSION = Constants.expoConfig?.version ?? '—';

function memoryDate(ts: number): string {
  if (!ts) return '';
  const d = new Date(ts * 1000);
  return `${d.getMonth() + 1}月${d.getDate()}日`;
}

export interface MemorySummary {
  total: number;
  byCategory: Record<string, number>;
  latest: AppMemory[];
}

/** 纯函数：按类别计数并取最近 N 条预览；不调网络，便于单测。 */
export function summarizeMemories(items: AppMemory[], total: number, preview = 3): MemorySummary {
  const byCategory: Record<string, number> = {};
  for (const m of items) {
    const k = m.category || '其他';
    byCategory[k] = (byCategory[k] ?? 0) + 1;
  }
  return { total, byCategory, latest: items.slice(0, preview) };
}

/** 纯函数：类别计数一行文案（最多展示前 3 类）。 */
export function categoryLine(summary: MemorySummary): string {
  return Object.entries(summary.byCategory)
    .slice(0, 3)
    .map(([k, v]) => `${k} ${v}`)
    .join(' · ');
}

export default function MeScreen() {
  const { theme, type } = useTheme();
  const go = useAppNavigate();
  const boot = useApp((s) => s.boot);
  const refresh = useApp((s) => s.refresh);
  const cid = boot?.active_character_id || boot?.characters?.[0]?.id || '';
  const meName = boot?.user?.display_name || boot?.user?.username || '你';

  // ── 画像（只读摘要；编辑在 /me/profile 独立页）────────────────────────
  const [profile, setProfile] = useState<UserProfile | null>(null);

  // ── 记忆摘要 ──────────────────────────────────────────────────────────
  const [memSummary, setMemSummary] = useState<MemorySummary | null>(null);
  const [memLoading, setMemLoading] = useState(false);

  // ── 连接信息（设置项本身已迁到 /settings，这里只留服务器排障入口）─────
  const [connOpen, setConnOpen] = useState(false);
  const [connUrl, setConnUrl] = useState('');
  const [connBusy, setConnBusy] = useState(false);
  const [connMsg, setConnMsg] = useState<string | null>(null);
  const [serverOk, setServerOk] = useState<boolean | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const taps = useRef(0);
  const tapTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const toastTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const showToast = (message: string) => {
    setToast(message);
    if (toastTimer.current) clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(null), 1800);
  };

  // ── 记忆摘要读取（失败静默，空态由卡片兜底）──────────────────────────
  const loadMemSummary = useCallback(async () => {
    if (!cid) return;
    setMemLoading(true);
    try {
      const res = await getMemories(cid, 20, 0, '');
      setMemSummary(summarizeMemories(res.items, res.total ?? res.items.length));
    } catch {
      setMemSummary(null);
    } finally {
      setMemLoading(false);
    }
  }, [cid]);

  const refreshProfile = useCallback(() => {
    getProfile()
      .then((res) => setProfile(res.profile))
      // 兜底从 store 取：不要把 boot.profile 放进依赖，否则 refresh→boot 变化→focus 重跑→refresh 会死循环打爆接口。
      .catch(() => setProfile(useApp.getState().boot?.profile ?? null));
  }, []);

  useEffect(() => {
    refreshProfile();
  }, [refreshProfile]);

  // 回到本页时刷新：画像 / 记忆摘要在别处改过（聊天、记一笔、编辑资料）都能立刻看到。
  useFocusEffect(
    useCallback(() => {
      refreshProfile();
      void refresh();
      void loadMemSummary();
    }, [refreshProfile, refresh, loadMemSummary]),
  );

  const openConn = () => {
    setConnUrl(getSavedApiBase() || getBaseUrl());
    setConnMsg(null);
    setConnOpen(true);
  };

  const onVersionTap = () => {
    taps.current += 1;
    if (tapTimer.current) clearTimeout(tapTimer.current);
    tapTimer.current = setTimeout(() => {
      taps.current = 0;
    }, 1200);
    if (taps.current >= 7) {
      taps.current = 0;
      openConn();
    }
  };

  const testConnection = async () => {
    const clean = connUrl.trim().replace(/\/+$/, '');
    if (!isValidApiBase(clean)) {
      setConnMsg('地址要像 http://… 或 https://…');
      return;
    }
    setConnBusy(true);
    setConnMsg(null);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 6000);
    try {
      const res = await fetch(`${clean}/api/health`, { signal: controller.signal });
      if (!res.ok) throw new Error('bad');
      await setApiBase(clean);
      refreshBaseUrl();
      await refresh();
      setConnMsg('连上了。她就在这儿。');
    } catch {
      setConnMsg('这个地址没回应。核对一下，再试。');
    } finally {
      clearTimeout(timer);
      setConnBusy(false);
    }
  };

  const baseHost = getBaseUrl().replace(/^https?:\/\//, '').replace(/\/+$/, '');

  useEffect(() => {
    let alive = true;
    const check = async () => {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 6000);
      try {
        const res = await fetch(`${getBaseUrl()}/api/health`, { signal: controller.signal });
        if (alive) setServerOk(res.ok);
      } catch {
        if (alive) setServerOk(false);
      } finally {
        clearTimeout(timer);
      }
    };
    setServerOk(null);
    void check();
    const poll = setInterval(check, 15000);
    return () => {
      alive = false;
      clearInterval(poll);
    };
  }, [baseHost, connOpen]);

  const profileFilled = profile
    ? [
        profile.nickname,
        profile.city,
        profile.occupation,
        profile.self_intro,
        profile.rhythm,
        profile.preferences,
        profile.boundaries,
        profile.important_people,
        profile.recent,
      ].filter((x) => !!x && String(x).trim()).length
    : 0;

  return (
    <Screen scroll padded={false} watercolor>
      <View style={[styles.profile, { backgroundColor: theme.surface }]}>
        <Image source={ME_AVATAR} style={styles.meAvatar} />
        <View style={{ flex: 1 }}>
          <Text style={[type.title, { color: theme.text, fontSize: 22, fontWeight: '600', fontFamily: serifFamily, letterSpacing: 0.5 }]} numberOfLines={1}>
            {meName}
          </Text>
          <Text style={[type.meta, { color: theme.text3, marginTop: 8, fontSize: 13.5 }]} numberOfLines={1}>
            {[profile?.city, profile?.occupation].filter((x) => !!x && String(x).trim()).join(' · ') ||
              '把这里当成只属于你的地方'}
          </Text>
        </View>
      </View>

      {/* 关于我：只留摘要卡，编辑收进独立页 /me/profile */}
      <Text style={[styles.section, type.meta, { color: theme.text3 }]}>关于我</Text>
      <Pressable
        onPress={() => go('/me/profile', () => showToast('编辑页暂时没准备好'))}
        accessibilityRole="button"
        accessibilityLabel="编辑关于我"
        style={({ pressed }) => [
          styles.card,
          {
            backgroundColor: theme.surface,
            borderColor: theme.line,
            opacity: pressed ? 0.85 : 1,
            paddingVertical: 14,
            paddingHorizontal: space.lg,
          },
        ]}
      >
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: space.md }}>
          <Image source={ME_AVATAR} style={styles.aboutAvatar} />
          <View style={{ flex: 1 }}>
            <Text style={[type.body, { color: theme.text, fontSize: 16, fontWeight: '500' }]} numberOfLines={1}>
              {profile?.nickname || meName}
            </Text>
            <Text style={[type.meta, { color: theme.text2, marginTop: 3 }]} numberOfLines={1}>
              {[profile?.city, profile?.occupation].filter((x) => !!x && String(x).trim()).join(' · ') ||
                (profileFilled > 0 ? `已填 ${profileFilled}/9 项` : '还没填，她只能猜')}
            </Text>
            <Text
              style={[type.meta, { color: theme.text3, marginTop: 4 }]}
              numberOfLines={1}
            >
              {profile?.self_intro?.trim() || '写两句，她会记得更牢'}
            </Text>
          </View>
          <View style={{ flexDirection: 'row', alignItems: 'center', gap: 2 }}>
            <Text style={[type.meta, { color: theme.her }]}>编辑</Text>
            <Ionicons name="chevron-forward" size={14} color={theme.her} />
          </View>
        </View>
      </Pressable>

      {/* 她记得的：紧凑摘要卡，完整编辑 / 筛选在记忆库页 */}
      <Text style={[styles.section, type.meta, { color: theme.text3 }]}>她记得的</Text>
      <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
        {memLoading ? (
          <View style={styles.memoryStatus}>
            <ActivityIndicator size="small" color={theme.accent} />
          </View>
        ) : !memSummary || memSummary.latest.length === 0 ? (
          <View style={styles.memoryRow}>
            <Text style={[type.meta, { color: theme.text3, flex: 1 }]}>她还在认识你。</Text>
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
                {index > 0 ? <Divider inset /> : null}
                <View style={styles.memoryRow}>
                  <View style={[styles.memoryDot, { backgroundColor: theme.her }]} />
                  <View style={{ flex: 1 }}>
                    <Text style={[type.body, { color: theme.text, lineHeight: 22 }]} numberOfLines={2}>
                      {memory.fact}
                    </Text>
                    <View style={styles.memoryMeta}>
                      <Text style={[type.meta, { color: theme.text3 }]}>{memory.category || '其他'}</Text>
                      {memory.created_at ? (
                        <Text style={[type.meta, { color: theme.text3 }]}>{memoryDate(memory.created_at)}</Text>
                      ) : null}
                    </View>
                  </View>
                </View>
              </View>
            ))}
          </>
        )}
        <Divider inset />
        <Pressable
          onPress={() => go('/settings/memories', () => showToast('记忆库暂时没准备好'))}
          style={styles.loadMore}
          accessibilityRole="button"
          accessibilityLabel="查看完整记忆库"
        >
          <Text style={[type.meta, { color: theme.her }]}>查看完整记忆库</Text>
          <Ionicons name="chevron-forward" size={14} color={theme.her} />
        </Pressable>
      </View>

      <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
        <Row
          label="她的服务器"
          value={serverOk === null ? '检查中' : serverOk ? '已连接' : '连不上'}
          icon="cloud-outline"
          chevron
          onPress={openConn}
        />
        <Divider inset />
        <Pressable onPress={onVersionTap}>
          {({ pressed }) => (
            <Row
              label="关于唯一的你"
              value={`v${APP_VERSION}`}
              icon="information-circle-outline"
              pressed={pressed}
            />
          )}
        </Pressable>
      </View>

      {/* 设置单独成一组放在最后：微信的「设置」就是这一行，不再有第二个入口 */}
      <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
        <Pressable onPress={() => go('/settings', () => {})} accessibilityRole="button">
          {({ pressed }) => (
            <Row label="设置" icon="options-outline" chevron pressed={pressed} />
          )}
        </Pressable>
      </View>

      <Text style={[type.meta, styles.footer, { color: theme.text3 }]}>唯一的你</Text>

      <Modal transparent visible={connOpen} animationType="fade" onRequestClose={() => setConnOpen(false)}>
        <Pressable
          style={[styles.connBackdrop, { backgroundColor: theme.overlay }]}
          onPress={() => setConnOpen(false)}
        >
          <Pressable
            style={[styles.connSheet, { backgroundColor: theme.surface, borderColor: theme.line }]}
            onPress={() => undefined}
          >
            <View style={styles.connHead}>
              <Text style={[type.title, { color: theme.text, fontSize: 18 }]}>她住在哪儿</Text>
              <Pressable onPress={() => setConnOpen(false)} hitSlop={space.sm}>
                <Ionicons name="close" size={20} color={theme.text3} />
              </Pressable>
            </View>
            <Text style={[type.meta, { color: theme.text2, marginTop: 6 }]}>
              搬到别处也能找到她。填上地址，试一下能不能连上。
            </Text>
            <TextInput
              value={connUrl}
              onChangeText={(text) => {
                setConnUrl(text);
                setConnMsg(null);
              }}
              autoCapitalize="none"
              autoCorrect={false}
              placeholder="https://…"
              placeholderTextColor={theme.text3}
              style={[
                styles.connInput,
                { color: theme.text, borderColor: theme.line, backgroundColor: theme.surface2 },
              ]}
            />
            {connMsg ? (
              <Text style={[type.meta, { color: connMsg.startsWith('连上了') ? theme.success : theme.danger, marginTop: 8 }]}>
                {connMsg}
              </Text>
            ) : null}
            <Pressable onPress={() => void testConnection()} disabled={connBusy}>
              <View style={[styles.connBtn, { backgroundColor: theme.her, opacity: connBusy ? 0.6 : 1 }]}>
                {connBusy ? (
                  <ActivityIndicator color={theme.onHer} size="small" />
                ) : (
                  <Text style={{ color: theme.onHer, fontSize: 15, fontWeight: '600' }}>连过去</Text>
                )}
              </View>
            </Pressable>
          </Pressable>
        </Pressable>
      </Modal>

      {toast ? (
        <View style={[styles.toast, { backgroundColor: theme.text }]}>
          <Text style={[type.meta, { color: theme.bg }]}>{toast}</Text>
        </View>
      ) : null}
    </Screen>
  );
}

function Row({
  label,
  value,
  icon,
  chevron,
  pressed,
  danger,
  onPress,
}: {
  label: string;
  value?: string;
  icon: keyof typeof Ionicons.glyphMap;
  chevron?: boolean;
  pressed?: boolean;
  danger?: boolean;
  onPress?: () => void;
}) {
  const { theme, type } = useTheme();
  return (
    <Pressable onPress={onPress} disabled={!onPress}>
      {({ pressed: p }) => (
        <View
          style={[
            styles.row,
            { backgroundColor: pressed || p ? theme.surface2 : 'transparent' },
          ]}
        >
          <View style={styles.rowLeft}>
            <Ionicons name={icon} size={18} color={danger ? theme.danger : theme.her} />
            <Text style={[type.body, { color: danger ? theme.danger : theme.text, fontSize: 16 }]}>
              {label}
            </Text>
          </View>
          <View style={styles.rowRight}>
            {value ? <Text style={[type.meta, { color: theme.text3 }]}>{value}</Text> : null}
            {chevron ? <Ionicons name="chevron-forward" size={15} color={theme.text3} /> : null}
          </View>
        </View>
      )}
    </Pressable>
  );
}

const styles = StyleSheet.create({
  profile: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingHorizontal: 20,
    paddingVertical: 22,
    gap: 14,
  },
  meAvatar: { width: 64, height: 64, borderRadius: 6 },
  aboutAvatar: { width: 46, height: 46, borderRadius: 4 },
  section: {
    marginTop: 18,
    marginBottom: 6,
    marginHorizontal: space.lg,
    letterSpacing: 0.2,
  },
  card: {
    marginHorizontal: 0,
    marginBottom: 8,
    overflow: 'hidden',
  },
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
  memoryStatus: { flexDirection: 'row', alignItems: 'center', gap: space.md, padding: space.lg },
  loadMore: {
    height: 44,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 4,
  },
  row: {
    height: 52,
    paddingHorizontal: space.lg,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  rowLeft: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  rowRight: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  footer: {
    textAlign: 'center',
    marginTop: space.xxl,
    marginBottom: space.xxl,
    letterSpacing: 2,
  },
  connBackdrop: { flex: 1, justifyContent: 'center', paddingHorizontal: space.xl },
  connSheet: {
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    padding: space.xl,
  },
  connHead: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  connInput: {
    height: 46,
    borderRadius: 8,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 12,
    marginTop: space.lg,
    fontSize: 14,
  },
  connBtn: {
    height: 46,
    borderRadius: 8,
    alignItems: 'center',
    justifyContent: 'center',
    marginTop: space.lg,
  },
  toast: {
    position: 'absolute',
    bottom: space.huge,
    alignSelf: 'center',
    paddingHorizontal: 14,
    paddingVertical: 8,
    borderRadius: radius.pill,
  },
});
