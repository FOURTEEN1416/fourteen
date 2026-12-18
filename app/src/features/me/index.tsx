/**
 * 「我」页：关于我画像 / 她记得的（记忆）/ 状态中心 / 陪伴设置。
 *
 * 红线：
 * - 不出现登录名/邮箱/编号这类技术标识；只显示「你」；
 * - 通知行写真实状态（已开启 / 去开启）；
 * - 没有二维码、没有管理员入口、不出现「无权限」；
 * - 版本号连点 7 次显示连接信息。
 *
 * 数据链：
 * - 画像：`getProfile` 读取，`putProfile` 局部更新；未保存改动有明确提示。
 * - 记忆：`getMemories` 分页 + 类别筛选；`patchMemory` 编辑，`deleteMemory` 删除（二次确认）。
 * - 状态中心：`getStatus(cid)`；取不到的块显示「暂时读不到」，不写 0 / 假数据。
 * - 清空这段记忆：`resetThread(cid)`，二次确认。
 * 入口显隐按 `bootstrap.features` 真实探针，不硬编码。
 */

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Image,
  Alert,
  Modal,
  Platform,
  Pressable,
  StyleSheet,
  Switch,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import Constants from 'expo-constants';
import { useFocusEffect } from '@react-navigation/native';

import {
  deleteMemory,
  getMemories,
  getProfile,
  getStatus,
  patchMemory,
  resetThread,
} from '../../api/appApi';
import { getBaseUrl, refreshBaseUrl } from '../../api/client';
import { getEmotionTrend, getPsychSnapshot, type PsychSnapshot } from '../../api/insightApi';
import { normalizeTrend, type EmotionTrendPoint } from './insightModel';
import { getSavedApiBase, isValidApiBase, setApiBase } from '../../api/base';
import { bindDevice } from '../../lib/notifications';
import { ME_AVATAR } from '../../lib/meAvatar';
import { useAppNavigate } from '../../navigation/appNavigate';
import { Divider, Screen } from '../../components/ui';
import { useApp } from '../../store/appStore';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, serifFamily, space } from '../../theme/tokens';
import type { AppMemory, StatusCenter, UserProfile } from '../../shared/contracts';

const APP_VERSION = Constants.expoConfig?.version ?? '1.3.1';

const MEMORY_CATEGORIES = ['', '偏好', '习惯', '关系', '经历', '约定'] as const;

function memoryDate(ts: number): string {
  if (!ts) return '';
  const d = new Date(ts * 1000);
  return `${d.getMonth() + 1}月${d.getDate()}日`;
}

function confidenceLabel(confidence: number): string {
  if (Number.isNaN(confidence)) return '';
  const pct = confidence <= 1 ? Math.round(confidence * 100) : Math.round(confidence);
  return `${pct}%`;
}

export default function MeScreen() {
  const { theme, type } = useTheme();
  const go = useAppNavigate();
  const boot = useApp((s) => s.boot);
  const settings = useApp((s) => s.settings);
  const features = useApp((s) => s.features);
  const updateSettings = useApp((s) => s.updateSettings);
  const refresh = useApp((s) => s.refresh);
  const logout = useApp((s) => s.logout);
  const cid = boot?.active_character_id || boot?.characters?.[0]?.id || '';
  const meName = boot?.user?.display_name || boot?.user?.username || '你';

  // ── 画像（只读摘要；编辑在 /me/profile 独立页）────────────────────────
  const [profile, setProfile] = useState<UserProfile | null>(null);

  // ── 记忆 ────────────────────────────────────────────────────────────
  const [memories, setMemories] = useState<AppMemory[]>([]);
  const [memTotal, setMemTotal] = useState(0);
  const [memOffset, setMemOffset] = useState(0);
  const [memLoading, setMemLoading] = useState(false);
  const [memError, setMemError] = useState<string | null>(null);
  const [memFilter, setMemFilter] = useState<string>('');
  const [editing, setEditing] = useState<AppMemory | null>(null);
  const [editFact, setEditFact] = useState('');
  const [editCategory, setEditCategory] = useState('偏好');
  const [editConfidence, setEditConfidence] = useState('80');
  const [editSaving, setEditSaving] = useState(false);

  // ── 状态中心 ────────────────────────────────────────────────────────
  const [status, setStatus] = useState<StatusCenter | null>(null);
  const [statusLoading, setStatusLoading] = useState(false);
  const [statusError, setStatusError] = useState<string | null>(null);

  // ── 洞察摘要（趋势条 + 快照一句话；完整页在 /me/insights 等独立屏）──────
  const [miniTrend, setMiniTrend] = useState<EmotionTrendPoint[]>([]);
  const [snapshot, setSnapshot] = useState<PsychSnapshot | null>(null);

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

  // ── 画像读取 ───────────────────────────────────────────────────────
  useEffect(() => {
    let alive = true;
    getProfile()
      .then((res) => {
        if (alive) setProfile(res.profile);
      })
      .catch(() => {
        if (alive) setProfile(boot?.profile ?? null);
      });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // ── 记忆读取 / 筛选 ────────────────────────────────────────────────
  const loadMemories = useCallback(
    async (offset: number, filter: string) => {
      if (!cid) return;
      setMemLoading(true);
      setMemError(null);
      try {
        const res = await getMemories(cid, 20, offset, filter);
        setMemories((prev) => (offset === 0 ? res.items : [...prev, ...res.items]));
        setMemTotal(res.total ?? res.items.length);
      } catch (err) {
        setMemError(err instanceof Error ? err.message : '她记得的暂时读不到');
      } finally {
        setMemLoading(false);
      }
    },
    [cid],
  );

  useEffect(() => {
    setMemOffset(0);
    void loadMemories(0, memFilter);
  }, [loadMemories, memFilter]);

  const loadMoreMemories = () => {
    if (memLoading || memories.length >= memTotal) return;
    const next = memOffset + 20;
    setMemOffset(next);
    void loadMemories(next, memFilter);
  };

  const openEdit = (memory: AppMemory) => {
    setEditing(memory);
    setEditFact(memory.fact);
    setEditCategory(memory.category || '偏好');
    setEditConfidence(String(Math.round(memory.confidence <= 1 ? memory.confidence * 100 : memory.confidence)));
  };

  const saveEdit = async () => {
    if (!editing || editSaving) return;
    const fact = editFact.trim();
    if (!fact) {
      setEditConfidence('80');
      return;
    }
    const confidence = Math.max(0, Math.min(100, Number(editConfidence) || 0)) / 100;
    setEditSaving(true);
    try {
      await patchMemory(editing.id, { fact, category: editCategory, confidence });
      setMemories((prev) =>
        prev.map((m) =>
          m.id === editing.id ? { ...m, fact, category: editCategory, confidence } : m,
        ),
      );
      setEditing(null);
    } catch (err) {
      Alert.alert('没保存', err instanceof Error ? err.message : '再试一次。');
    } finally {
      setEditSaving(false);
    }
  };

  const removeMemory = (memory: AppMemory) => {
    Alert.alert('删掉这条记忆', '她会忘掉这件事，确定？', [
      { text: '取消', style: 'cancel' },
      {
        text: '删除',
        style: 'destructive',
        onPress: async () => {
          try {
            await deleteMemory(memory.id);
            setMemories((prev) => prev.filter((m) => m.id !== memory.id));
            setMemTotal((t) => Math.max(0, t - 1));
          } catch (err) {
            Alert.alert('没删掉', err instanceof Error ? err.message : '再试一次。');
          }
        },
      },
    ]);
  };

  // ── 状态中心 ────────────────────────────────────────────────────────
  const loadStatus = useCallback(() => {
    if (!cid) return () => {};
    let alive = true;
    setStatusLoading(true);
    setStatusError(null);
    getStatus(cid)
      .then((res) => {
        if (alive) setStatus(res);
      })
      .catch((err) => {
        if (alive) setStatusError(err instanceof Error ? err.message : '暂时读不到');
      })
      .finally(() => {
        if (alive) setStatusLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [cid]);

  useEffect(() => loadStatus(), [loadStatus]);

  // ── 洞察摘要：趋势条 + 快照一句话，失败静默（独立屏再读完整数据）──────
  const loadInsights = useCallback(() => {
    let alive = true;
    getEmotionTrend(7)
      .then((res) => {
        if (alive) setMiniTrend(normalizeTrend(res.trend ?? []));
      })
      .catch(() => undefined);
    getPsychSnapshot()
      .then((res) => {
        if (alive) setSnapshot(res);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);

  useEffect(() => loadInsights(), [loadInsights]);

  // 回到本页时刷新：画像 / 状态 / 记忆 / 陪伴统计在别处改过（聊天、记一笔、编辑资料）都能立刻看到。
  useFocusEffect(
    useCallback(() => {
      let alive = true;
      getProfile()
        .then((res) => {
          if (alive) setProfile(res.profile);
        })
        .catch(() => {});
      void refresh();
      setMemOffset(0);
      void loadMemories(0, memFilter);
      const cancelStatus = loadStatus();
      const cancelInsights = loadInsights();
      return () => {
        alive = false;
        cancelStatus();
        cancelInsights();
      };
    }, [loadMemories, loadStatus, loadInsights, memFilter, refresh]),
  );

  // ── 通知权限已迁到 /settings，这里不再探测 ──────────────────────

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

  const onResetThread = () => {
    if (!cid) return;
    Alert.alert('清空这段记忆', '清空后她会重新认识你，聊天记录还在。确定？', [
      { text: '取消', style: 'cancel' },
      {
        text: '清空',
        style: 'destructive',
        onPress: async () => {
          try {
            await resetThread(cid);
            showToast('她重新认识你了，聊天记录还在');
          } catch (err) {
            Alert.alert('没清掉', err instanceof Error ? err.message : '再试一次。');
          }
        },
      },
    ]);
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
          {/* 不出现「微信号」字段：资料块只留名字 + 一句状态（1.4.6 按用户反馈移除） */}
          <Text style={[type.meta, { color: theme.text3, marginTop: 8, fontSize: 13.5 }]} numberOfLines={1}>
            {status?.intimacy?.days_together
              ? `她陪了你 ${status.intimacy.days_together} 天`
              : [profile?.city, profile?.occupation].filter((x) => !!x && String(x).trim()).join(' · ') ||
                '把这里当成只属于你的地方'}
          </Text>
        </View>
      </View>

      {/* 关于我：只留摘要卡，编辑收进独立页 /me/profile（P0 UI 结构） */}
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

      {/* 她记得的：分页 + 筛选 + 编辑 / 删除 */}
      <Text style={[styles.section, type.meta, { color: theme.text3 }]}>她记得的</Text>
      <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
        <View style={styles.filterRow}>
          {MEMORY_CATEGORIES.map((cat) => (
            <Pressable
              key={cat || 'all'}
              onPress={() => setMemFilter(cat)}
              style={[
                styles.chip,
                {
                  backgroundColor: memFilter === cat ? theme.accentSoft : theme.surface2,
                  borderColor: memFilter === cat ? theme.accent : theme.line,
                },
              ]}
            >
              <Text style={[type.meta, { color: memFilter === cat ? theme.accent : theme.text2 }]}>
                {cat || '全部'}
              </Text>
            </Pressable>
          ))}
        </View>

        {memError ? (
          <View style={styles.memoryStatus}>
            <Text style={[type.meta, { color: theme.danger }]}>{memError}</Text>
            <Pressable onPress={() => void loadMemories(0, memFilter)} hitSlop={space.sm}>
              <Text style={[type.meta, { color: theme.her }]}>重试</Text>
            </Pressable>
          </View>
        ) : memories.length === 0 && !memLoading ? (
          <View style={styles.memoryRow}>
            <Text style={[type.meta, { color: theme.text3, flex: 1 }]}>她还在认识你。</Text>
          </View>
        ) : (
          memories.map((memory, index) => (
            <View key={memory.id}>
              {index > 0 ? <Divider inset /> : null}
              <View style={styles.memoryRow}>
                <View style={[styles.memoryDot, { backgroundColor: theme.her }]} />
                <View style={{ flex: 1 }}>
                  <Text style={[type.body, { color: theme.text, lineHeight: 22 }]} numberOfLines={3}>
                    {memory.fact}
                  </Text>
                  <View style={styles.memoryMeta}>
                    <Text style={[type.meta, { color: theme.text3 }]}>{memory.category || '其他'}</Text>
                    {memory.confidence != null ? (
                      <Text style={[type.meta, { color: theme.text3 }]}>
                        把握 {confidenceLabel(memory.confidence)}
                      </Text>
                    ) : null}
                    {memory.created_at ? (
                      <Text style={[type.meta, { color: theme.text3 }]}>{memoryDate(memory.created_at)}</Text>
                    ) : null}
                  </View>
                </View>
                <View style={styles.memoryActions}>
                  <Pressable onPress={() => openEdit(memory)} hitSlop={space.sm} accessibilityRole="button">
                    <Ionicons name="create-outline" size={18} color={theme.her} />
                  </Pressable>
                  <Pressable onPress={() => removeMemory(memory)} hitSlop={space.sm} accessibilityRole="button">
                    <Ionicons name="trash-outline" size={18} color={theme.danger} />
                  </Pressable>
                </View>
              </View>
            </View>
          ))
        )}

        {memories.length < memTotal ? (
          <Pressable
            onPress={loadMoreMemories}
            style={[styles.loadMore, { borderTopColor: theme.line }]}
            disabled={memLoading}
          >
            {memLoading ? (
              <ActivityIndicator size="small" color={theme.accent} />
            ) : (
              <Text style={[type.meta, { color: theme.her }]}>加载更多</Text>
            )}
          </Pressable>
        ) : null}
      </View>

      {/* 状态中心 */}
      <Text style={[styles.section, type.meta, { color: theme.text3 }]}>状态中心</Text>
      <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
        {statusLoading ? (
          <View style={styles.memoryStatus}>
            <ActivityIndicator size="small" color={theme.accent} />
          </View>
        ) : statusError ? (
          <View style={styles.memoryStatus}>
            <Text style={[type.meta, { color: theme.text3 }]}>暂时读不到</Text>
          </View>
        ) : status ? (
          <>
            <StatusRow label="情绪" value={status.emotion ? `${status.emotion.label} · ${status.emotion.energy}` : '暂时读不到'} />
            {status.emotion?.sentence ? (
              <Text style={[type.meta, { color: theme.text2, paddingHorizontal: space.lg, paddingBottom: space.md }]}>
                {status.emotion.sentence}
              </Text>
            ) : null}
            <Divider inset />
            <StatusRow
              label="亲密"
              value={
                status.intimacy
                  ? `${status.intimacy.days_together} 天 · ${status.intimacy.message_count} 条 · ${status.intimacy.stage}`
                  : '暂时读不到'
              }
            />
            <Divider inset />
            <StatusRow label="记忆" value={`${status.memory.total} 条`} />
            <Divider inset />
            <StatusRow label="画像" value={status.profile_filled ? '已填好' : '还没填'} />
            <Divider inset />
            <StatusRow label="主动消息" value={status.proactive.available ? '可用' : '暂不可用'} />
          </>
        ) : (
          <View style={styles.memoryStatus}>
            <Text style={[type.meta, { color: theme.text3 }]}>暂时读不到</Text>
          </View>
        )}
      </View>

      {/* 洞察与陪伴：趋势条 + 快照一句话 + 三个独立屏入口 */}
      <Text style={[styles.section, type.meta, { color: theme.text3 }]}>她的心情</Text>
      <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
        {miniTrend.length > 0 ? (
          <View style={styles.miniChart}>
            {miniTrend.slice(-7).map((p) => (
              <View key={p.day} style={styles.miniCol}>
                <View
                  style={[
                    styles.miniBar,
                    {
                      height: Math.max(4, 44 * Math.max(0, Math.min(1, (p.value + 100) / 200))),
                      backgroundColor: p.value >= 0 ? theme.accent : theme.danger,
                    },
                  ]}
                />
              </View>
            ))}
          </View>
        ) : null}
        {snapshot?.summary ? (
          <Text
            style={[type.meta, { color: theme.text2, paddingHorizontal: space.lg, paddingTop: miniTrend.length ? space.sm : space.md }]}
            numberOfLines={2}
          >
            {snapshot.summary}
          </Text>
        ) : null}
        <Divider inset />
        <Row
          label="情绪与心理"
          icon="pulse-outline"
          chevron
          onPress={() => go('/me/insights', () => showToast('页面暂时没准备好'))}
        />
        <Divider inset />
        <Row
          label="成就墙"
          icon="ribbon-outline"
          chevron
          onPress={() => go('/me/achievements', () => showToast('页面暂时没准备好'))}
        />
        <Divider inset />
        <Row
          label="日记"
          icon="book-outline"
          chevron
          onPress={() => go('/me/diary', () => showToast('页面暂时没准备好'))}
        />
      </View>

      <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
        <Row
          label="她们"
          value={boot?.characters?.length ? `${boot.characters.length} 位` : undefined}
          icon="heart-outline"
          chevron
          onPress={() => go('/cast')}
        />
        <Divider inset />
        <Row
          label="她的服务器"
          value={serverOk === null ? '检查中' : serverOk ? '已连接' : '连不上'}
          icon="cloud-outline"
          chevron
          onPress={openConn}
        />
        <Divider inset />
        <Pressable onPress={onResetThread}>
          {({ pressed }) => (
            <Row label="清空这段记忆" icon="refresh-outline" danger pressed={pressed} />
          )}
        </Pressable>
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

      <Modal transparent visible={editing != null} animationType="fade" onRequestClose={() => setEditing(null)}>
        <Pressable style={styles.connBackdrop} onPress={() => setEditing(null)}>
          <Pressable
            style={[styles.connSheet, { backgroundColor: theme.surface, borderColor: theme.line }]}
            onPress={() => undefined}
          >
            <View style={styles.connHead}>
              <Text style={[type.title, { color: theme.text, fontSize: 18 }]}>编辑记忆</Text>
              <Pressable onPress={() => setEditing(null)} hitSlop={space.sm}>
                <Ionicons name="close" size={20} color={theme.text3} />
              </Pressable>
            </View>
            <TextInput
              value={editFact}
              onChangeText={setEditFact}
              placeholder="这件事是什么"
              placeholderTextColor={theme.text3}
              multiline
              style={[styles.editTextArea, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
            />
            <View style={styles.editRow}>
              <Text style={[type.meta, { color: theme.text2 }]}>类别</Text>
              <View style={styles.editChips}>
                {['偏好', '习惯', '关系', '经历', '约定'].map((cat) => (
                  <Pressable
                    key={cat}
                    onPress={() => setEditCategory(cat)}
                    style={[
                      styles.chip,
                      {
                        backgroundColor: editCategory === cat ? theme.accentSoft : theme.surface2,
                        borderColor: editCategory === cat ? theme.accent : theme.line,
                      },
                    ]}
                  >
                    <Text style={[type.meta, { color: editCategory === cat ? theme.accent : theme.text2 }]}>{cat}</Text>
                  </Pressable>
                ))}
              </View>
            </View>
            <View style={styles.editRow}>
              <Text style={[type.meta, { color: theme.text2 }]}>把握（0–100）</Text>
              <TextInput
                value={editConfidence}
                onChangeText={setEditConfidence}
                keyboardType="number-pad"
                placeholder="80"
                placeholderTextColor={theme.text3}
                style={[styles.editConfInput, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
              />
            </View>
            <Pressable onPress={() => void saveEdit()} disabled={editSaving}>
              <View style={[styles.connBtn, { backgroundColor: theme.her, opacity: editSaving ? 0.6 : 1 }]}>
                {editSaving ? (
                  <ActivityIndicator color="#FFFBF4" size="small" />
                ) : (
                  <Text style={{ color: '#FFFBF4', fontSize: 15, fontWeight: '600' }}>保存</Text>
                )}
              </View>
            </Pressable>
          </Pressable>
        </Pressable>
      </Modal>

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
                  <ActivityIndicator color="#FFFBF4" size="small" />
                ) : (
                  <Text style={{ color: '#FFFBF4', fontSize: 15, fontWeight: '600' }}>连过去</Text>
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

function StatusRow({ label, value }: { label: string; value: string }) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.row}>
      <View style={styles.rowLeft}>
        <Ionicons name="ellipse-outline" size={16} color={theme.her} />
        <Text style={[type.body, { color: theme.text, fontSize: 15 }]}>{label}</Text>
      </View>
      <Text style={[type.meta, { color: theme.text2 }]} numberOfLines={1}>{value}</Text>
    </View>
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
  header: { paddingHorizontal: space.xl, paddingTop: space.lg, paddingBottom: space.md },
  profile: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingHorizontal: 20,
    paddingVertical: 22,
    gap: 14,
  },
  meAvatar: { width: 64, height: 64, borderRadius: 6 },
  aboutAvatar: { width: 46, height: 46, borderRadius: 4 },
  meTile: {
    width: 56,
    height: 56,
    borderRadius: 10,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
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
  groupTitle: { paddingHorizontal: space.lg, paddingTop: space.md, paddingBottom: space.xs, letterSpacing: 0.4 },
  fieldRow: { paddingHorizontal: space.lg, paddingVertical: space.sm, gap: space.xs },
  fieldLabel: { marginBottom: space.xs },
  fieldInput: {
    borderRadius: radius.input,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: space.md,
    paddingVertical: space.sm,
    fontSize: 14,
  },
  saveRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    paddingHorizontal: space.lg,
    paddingVertical: space.md,
  },
  saveBtn: {
    height: 40,
    paddingHorizontal: space.lg,
    borderRadius: radius.button,
    alignItems: 'center',
    justifyContent: 'center',
  },
  filterRow: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm, padding: space.lg },
  miniChart: { flexDirection: 'row', alignItems: 'flex-end', gap: 6, paddingHorizontal: space.lg, paddingTop: space.md, height: 44 },
  miniCol: { flex: 1, alignItems: 'center' },
  miniBar: { width: '70%', borderRadius: radius.sm },
  chip: {
    paddingHorizontal: space.md,
    height: 30,
    borderRadius: radius.button,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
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
  memoryActions: { flexDirection: 'row', alignItems: 'center', gap: space.md, paddingLeft: space.sm },
  memoryStatus: { flexDirection: 'row', alignItems: 'center', gap: space.md, padding: space.lg },
  loadMore: {
    height: 44,
    alignItems: 'center',
    justifyContent: 'center',
    borderTopWidth: StyleSheet.hairlineWidth,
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
  editTextArea: {
    minHeight: 72,
    borderRadius: radius.input,
    borderWidth: StyleSheet.hairlineWidth,
    padding: space.md,
    fontSize: 14,
    marginTop: space.md,
    textAlignVertical: 'top',
  },
  editRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    marginTop: space.md,
  },
  editChips: { flex: 1, flexDirection: 'row', flexWrap: 'wrap', gap: space.sm },
  editConfInput: {
    width: 80,
    height: 40,
    borderRadius: radius.input,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: space.md,
    fontSize: 14,
    textAlign: 'center',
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

