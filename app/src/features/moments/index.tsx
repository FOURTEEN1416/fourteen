/**
 * 朋友圈（F04–F08）：完整动态流。
 *
 * 链路：
 * - 首屏 / 下拉刷新：`getMoments(cid, 10, 0)`；触底加载用 `next_before_ts` 游标分页。
 * - 发布：`createMoment`；配图只允许 life-tomato / life-desk / life-dusk 三张无脸场景。
 * - 点赞：乐观更新，失败回滚（`likeMoment`）。
 * - 评论：`addMomentComment`；「让她回一句」走 `aiReplyMoment`，气泡依次落为她的评论。
 * - 删除：长按自己的动态，`deleteMoment`，二次确认。
 *
 * 错误态必须可见：首屏失败显示「她的日常暂时没加载出来」+ 重试，禁止静默空列表；
 * 空态给一句人话 + 「发一条」。
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  FlatList,
  Image,
  Modal,
  Pressable,
  RefreshControl,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { useNavigation } from '@react-navigation/native';
import { Ionicons } from '@expo/vector-icons';

import {
  createMoment,
  deleteMoment,
  getMoments,
  likeMoment,
} from '../../api/appApi';
import { AppBar, EmptyState, ErrorState, PrimaryButton, Screen } from '../../components/ui';
import { characterImage } from '../../lib/characterImage';
import type { AppMoment, CharacterPhotoKey } from '../../shared/contracts';
import { useApp } from '../../store/appStore';
import { radius, space, touch } from '../../theme/tokens';
import MomentItem from './MomentItem';

const PAGE = 10;

/** 仅允许三张无脸生活场景；真人脸 key 会被后端 422 拒绝。 */
const IMAGE_OPTIONS: ReadonlyArray<{ key: CharacterPhotoKey; label: string }> = [
  { key: 'life-tomato', label: '厨房' },
  { key: 'life-desk', label: '书桌' },
  { key: 'life-dusk', label: '傍晚' },
];

export default function MomentsScreen() {
  const navigation = useNavigation();
  const boot = useApp((s) => s.boot);
  const cid = boot?.active_character_id || boot?.characters?.[0]?.id || '';
  const herName = boot?.characters.find((c) => c.id === cid)?.name ?? '她';

  const [items, setItems] = useState<AppMoment[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [nextBefore, setNextBefore] = useState<number | null>(null);

  const [composerOpen, setComposerOpen] = useState(false);
  const [text, setText] = useState('');
  const [imageKey, setImageKey] = useState<CharacterPhotoKey | ''>('');
  const [place, setPlace] = useState('');
  const [mood, setMood] = useState('');
  const [posting, setPosting] = useState(false);

  const nextBeforeRef = useRef<number | null>(null);
  nextBeforeRef.current = nextBefore;

  const load = useCallback(
    async (first: boolean) => {
      if (first) {
        setLoading(true);
        setError(null);
      } else {
        setLoadingMore(true);
      }
      try {
        const res = await getMoments(cid, PAGE, first ? 0 : nextBeforeRef.current ?? 0);
        const incoming = res.items ?? [];
        setItems((prev) => (first ? incoming : [...prev, ...incoming]));
        setNextBefore(res.next_before_ts ?? null);
      } catch (err) {
        const message = err instanceof Error ? err.message : '她的日常暂时没加载出来';
        if (first) setError(message);
      } finally {
        setLoading(false);
        setLoadingMore(false);
      }
    },
    [cid],
  );

  useEffect(() => {
    void load(true);
  }, [load]);

  const onRefresh = async () => {
    setRefreshing(true);
    await load(true);
    setRefreshing(false);
  };

  const onEndReached = () => {
    if (nextBefore != null && !loadingMore && !loading && !error) void load(false);
  };

  const onLike = useCallback(
    async (moment: AppMoment) => {
      const prev = items.find((i) => i.id === moment.id);
      if (!prev) return;
      const nextLiked = !prev.liked;
      const optimistic = {
        ...prev,
        liked: nextLiked,
        likes: Math.max(0, prev.likes + (nextLiked ? 1 : -1)),
      };
      setItems((prevItems) => prevItems.map((i) => (i.id === moment.id ? optimistic : i)));
      try {
        const res = await likeMoment(moment.id, nextLiked);
        setItems((prevItems) =>
          prevItems.map((i) => (i.id === moment.id ? { ...i, liked: res.liked, likes: res.likes } : i)),
        );
      } catch {
        setItems((prevItems) => prevItems.map((i) => (i.id === moment.id ? prev : i)));
      }
    },
    [items],
  );

  const onDelete = useCallback(
    (moment: AppMoment) => {
      Alert.alert('删除这条动态', '删了就找不回来了，确定？', [
        { text: '取消', style: 'cancel' },
        {
          text: '删除',
          style: 'destructive',
          onPress: async () => {
            try {
              await deleteMoment(moment.id);
              setItems((prev) => prev.filter((i) => i.id !== moment.id));
            } catch (err) {
              Alert.alert('没删掉', err instanceof Error ? err.message : '再试一次。');
            }
          },
        },
      ]);
    },
    [],
  );

  const openComposer = () => {
    setText('');
    setImageKey('');
    setPlace('');
    setMood('');
    setComposerOpen(true);
  };

  const post = async () => {
    const body = text.trim();
    if (!body || posting) return;
    setPosting(true);
    try {
      const created = await createMoment({
        text: body,
        image_key: imageKey || undefined,
        place: place.trim() || undefined,
        mood: mood.trim() || undefined,
        character_id: cid || undefined,
      });
      setItems((prev) => [created, ...prev]);
      setComposerOpen(false);
    } catch (err) {
      Alert.alert('没发出去', err instanceof Error ? err.message : '再试一次。');
    } finally {
      setPosting(false);
    }
  };

  const renderItem = ({ item }: { item: AppMoment }) => (
    <MomentItem
      moment={item}
      cid={cid}
      authorName={item.author_kind === 'user' ? '我' : herName}
      onLike={onLike}
      onLongPress={item.author_kind === 'user' ? onDelete : () => undefined}
    />
  );

  const listHeader = (
    <View style={styles.composeEntry}>
      <Pressable onPress={openComposer} style={styles.composeBtn}>
        <Ionicons name="create-outline" size={18} color="#FFF" />
        <Text style={styles.composeBtnText}>说点什么</Text>
      </Pressable>
    </View>
  );

  const footer = loadingMore ? (
    <View style={styles.footerStatus}>
      <ActivityIndicator size="small" color="#B4703F" />
      <Text style={styles.footerText}>正在翻更早的…</Text>
    </View>
  ) : (
    <View />
  );

  return (
    <Screen padded={false}>
      <AppBar title="她的日常" subtitle="你们一起路过的日子" onBack={() => navigation.goBack()} />

      {loading && !refreshing ? (
        <View style={styles.center}>
          <ActivityIndicator size="large" color="#B4703F" />
        </View>
      ) : error && items.length === 0 ? (
        <ErrorState
          title="她的日常暂时没加载出来"
          description={error}
          retryLabel="再试一次"
          onRetry={() => void load(true)}
        />
      ) : items.length === 0 ? (
        <EmptyState
          title="这里还静悄悄的"
          description="发一条日常，让她记得你们的今天。"
          action={<PrimaryButton label="发一条" onPress={openComposer} />}
        />
      ) : (
        <FlatList
          data={items}
          renderItem={renderItem}
          keyExtractor={(item) => item.id}
          onRefresh={onRefresh}
          refreshing={refreshing}
          onEndReached={onEndReached}
          onEndReachedThreshold={0.4}
          ListHeaderComponent={listHeader}
          ListFooterComponent={footer}
          showsVerticalScrollIndicator={false}
          contentContainerStyle={styles.listContent}
          refreshControl={
            <RefreshControl refreshing={refreshing} onRefresh={onRefresh} tintColor="#B4703F" />
          }
        />
      )}

      {/* 发布弹层：文字 + 可选无脸配图 + 地点 / 心情 */}
      <Modal transparent visible={composerOpen} animationType="fade" onRequestClose={() => setComposerOpen(false)}>
        <Pressable style={styles.backdrop} onPress={() => setComposerOpen(false)}>
          <Pressable style={styles.sheet} onPress={() => undefined}>
            <View style={styles.sheetHead}>
              <Text style={styles.sheetTitle}>说点什么</Text>
              <Pressable onPress={() => setComposerOpen(false)} hitSlop={space.sm}>
                <Ionicons name="close" size={20} color="#9A948C" />
              </Pressable>
            </View>

            <TextInput
              value={text}
              onChangeText={setText}
              placeholder="今天过得怎么样…"
              placeholderTextColor="#9A948C"
              multiline
              autoFocus
              style={styles.textArea}
            />

            <Text style={styles.pickerLabel}>配图（可选，无脸场景）</Text>
            <View style={styles.imageRow}>
              {IMAGE_OPTIONS.map((opt) => {
                const source = characterImage(cid, opt.key);
                const active = imageKey === opt.key;
                return (
                  <Pressable
                    key={opt.key}
                    onPress={() => setImageKey(active ? '' : opt.key)}
                    style={[styles.imagePick, active ? styles.imagePickActive : null]}
                  >
                    {source ? (
                      <Image source={source} style={styles.imagePickImg} resizeMode="cover" />
                    ) : (
                      <View style={styles.imagePickEmpty} />
                    )}
                    <Text style={styles.imagePickLabel}>{opt.label}</Text>
                  </Pressable>
                );
              })}
            </View>

            <View style={styles.metaRow}>
              <TextInput
                value={place}
                onChangeText={setPlace}
                placeholder="地点（可选）"
                placeholderTextColor="#9A948C"
                style={styles.metaInput}
              />
              <TextInput
                value={mood}
                onChangeText={setMood}
                placeholder="心情（可选）"
                placeholderTextColor="#9A948C"
                style={styles.metaInput}
              />
            </View>

            <PrimaryButton
              label={posting ? '发布中…' : '发布'}
              disabled={!text.trim() || posting}
              onPress={() => void post()}
            />
          </Pressable>
        </Pressable>
      </Modal>
    </Screen>
  );
}

const styles = StyleSheet.create({
  center: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  listContent: { paddingBottom: space.huge },
  composeEntry: { paddingHorizontal: space.lg, marginBottom: space.md },
  composeBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    height: touch.min,
    borderRadius: radius.button,
    backgroundColor: '#B4703F',
    paddingHorizontal: space.lg,
  },
  composeBtnText: { color: '#FFF', fontSize: 15, fontWeight: '600' },
  footerStatus: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: space.sm, paddingVertical: space.lg },
  footerText: { fontSize: 12.5, color: '#9A948C' },

  backdrop: { flex: 1, justifyContent: 'flex-end', backgroundColor: 'rgba(23,22,20,0.32)' },
  sheet: {
    backgroundColor: '#FBF7EC',
    borderTopLeftRadius: radius.card,
    borderTopRightRadius: radius.card,
    padding: space.xl,
    gap: space.md,
  },
  sheetHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  sheetTitle: { fontSize: 18, fontWeight: '600', color: '#171614' },
  textArea: {
    minHeight: 96,
    maxHeight: 220,
    backgroundColor: '#F2EFE9',
    borderRadius: radius.input,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: '#E7E2D9',
    padding: space.md,
    fontSize: 15,
    color: '#171614',
  },
  pickerLabel: { fontSize: 12, color: '#9A948C', letterSpacing: 0.3 },
  imageRow: { flexDirection: 'row', gap: space.md },
  imagePick: { width: 84, alignItems: 'center', gap: space.xs },
  imagePickActive: { opacity: 0.85 },
  imagePickImg: { width: 84, height: 84, borderRadius: radius.bubble },
  imagePickEmpty: { width: 84, height: 84, borderRadius: radius.bubble, backgroundColor: '#E7E2D9' },
  imagePickLabel: { fontSize: 11, color: '#6B6660' },
  metaRow: { flexDirection: 'row', gap: space.md },
  metaInput: {
    flex: 1,
    height: 44,
    backgroundColor: '#F2EFE9',
    borderRadius: radius.input,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: '#E7E2D9',
    paddingHorizontal: space.md,
    fontSize: 14,
    color: '#171614',
  },
});
