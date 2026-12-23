/**
 * 她的朋友圈（微信朋友圈式，2026-12-15 视觉重做）。
 *
 * 还原微信朋友圈的关键结构：
 * - 顶部大封面（生活场景图）+ 右下角方形头像与昵称；左上返回、右上相机发表；
 *   下滑后顶栏渐变为白底 + 「朋友圈」标题。
 * - 动态全宽白底列表（无卡片、无外边距），方形头像 + 链接色昵称 + 正文 +
 *   单图 + 地点 + 时间/删除 + 「···」按钮 + 灰底赞评块（赞名单 / 内联评论）。
 * - 点「···」弹出微信式深色「赞 | 评论」气泡；评论在底部输入条发送（微信绿按钮），
 *   旁边保留「让她回一句」（AI 回复）。
 * - 发表为微信式全屏编辑页：左上取消、右上绿色发表、正文、配图、所在位置、心情。
 *
 * 数据链：首屏 / 下拉刷新 getMoments；触底 next_before_ts 分页；点赞乐观更新失败回滚；
 * 评论 / 点赞名单随动态一次下发；发布 createMoment；删除仅自己的动态。
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  FlatList,
  Image,
  KeyboardAvoidingView,
  Modal,
  Platform,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
  type NativeScrollEvent,
  type NativeSyntheticEvent,
} from 'react-native';
import { useNavigation } from '@react-navigation/native';
import { Ionicons } from '@expo/vector-icons';
import { LinearGradient } from 'expo-linear-gradient';
import { StatusBar } from 'expo-status-bar';
import { SafeAreaView, useSafeAreaInsets } from 'react-native-safe-area-context';
import { launchImageLibraryAsync } from 'expo-image-picker';

import {
  createMoment,
  deleteMoment,
  getMoments,
  likeMoment,
} from '../../api/appApi';
import { Avatar } from '../../components/Avatar';
import { PaperBackdrop } from '../../components/PaperBackdrop';
import { characterImage } from '../../lib/characterImage';
import type { AppMoment, CharacterPhotoKey } from '../../shared/contracts';
import { useApp } from '../../store/appStore';
import { useTheme } from '../../theme/ThemeProvider';
import { serifFamily } from '../../theme/tokens';
import MomentItem from './MomentItem';
import { momentPalette, VISIBILITY_OPTIONS, type MomentVisibility } from './palette';

const PAGE = 10;
const COVER_H = 240;

/** 仅允许三张无脸生活场景；真人脸 key 会被后端 422 拒绝。 */
const IMAGE_OPTIONS: ReadonlyArray<{ key: CharacterPhotoKey; label: string }> = [
  { key: 'life-tomato', label: '厨房' },
  { key: 'life-desk', label: '书桌' },
  { key: 'life-dusk', label: '傍晚' },
];

/**
 * 发表草稿里的自选媒体（本机 uri；发表成功并落库后才随本地乐观条目携带，
 * 服务端不支持媒体字段，刷新后不展示附件）。
 */
interface DraftAttachment {
  kind: 'image' | 'video';
  uri: string;
  durationMs?: number;
}

export default function MomentsScreen() {
  const navigation = useNavigation();
  const { theme } = useTheme();
  const P = momentPalette(theme);
  const insets = useSafeAreaInsets();
  const boot = useApp((s) => s.boot);
  const cid = boot?.active_character_id || boot?.characters?.[0]?.id || '';
  const herName = boot?.characters.find((c) => c.id === cid)?.name ?? '她';
  const myName =
    (boot?.user?.display_name || boot?.user?.username || '我').trim() || '我';

  const [items, setItems] = useState<AppMoment[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loadMoreError, setLoadMoreError] = useState<string | null>(null);
  const [nextBefore, setNextBefore] = useState<number | null>(null);
  const [scrolled, setScrolled] = useState(false);

  const [composerOpen, setComposerOpen] = useState(false);
  const [text, setText] = useState('');
  const [imageKey, setImageKey] = useState<CharacterPhotoKey | ''>('');
  const [place, setPlace] = useState('');
  const [mood, setMood] = useState('');
  const [attachment, setAttachment] = useState<DraftAttachment | null>(null);
  const [visibility, setVisibility] = useState<MomentVisibility>('public');
  const [posting, setPosting] = useState(false);

  const nextBeforeRef = useRef<number | null>(null);
  nextBeforeRef.current = nextBefore;
  const scrolledRef = useRef(false);
  const listRef = useRef<FlatList<AppMoment>>(null);
  const composerInputRef = useRef<React.ComponentRef<typeof TextInput>>(null);

  const load = useCallback(
    async (first: boolean) => {
      if (first) {
        setLoading(true);
        setError(null);
      } else {
        setLoadingMore(true);
        setLoadMoreError(null);
      }
      try {
        const res = await getMoments(cid, PAGE, first ? 0 : nextBeforeRef.current ?? 0);
        const incoming = res.items ?? [];
        setItems((prev) => (first ? incoming : [...prev, ...incoming]));
        setNextBefore(res.next_before_ts ?? null);
      } catch (err) {
        const message = err instanceof Error ? err.message : '她的日常暂时没加载出来';
        if (first) setError(message);
        else setLoadMoreError(message);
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

  // Modal 里的 autoFocus 在 Android 上常不生效：发表页挂载后手动 focus。
  useEffect(() => {
    if (!composerOpen) return;
    const t = setTimeout(() => composerInputRef.current?.focus(), 220);
    return () => clearTimeout(t);
  }, [composerOpen]);

  const onRefresh = async () => {
    setRefreshing(true);
    await load(true);
    setRefreshing(false);
  };

  const onEndReached = () => {
    if (nextBefore != null && !loadingMore && !loading && !error && !loadMoreError) {
      void load(false);
    }
  };

  const onScroll = (e: NativeSyntheticEvent<NativeScrollEvent>) => {
    const y = e.nativeEvent.contentOffset.y;
    const next = y > COVER_H - 46;
    if (next !== scrolledRef.current) {
      scrolledRef.current = next;
      setScrolled(next);
    }
  };

  const onLike = useCallback(
    async (moment: AppMoment) => {
      // 基于最新 prev 做乐观更新；holder 仅用于回滚时取回快照，不依赖外层 items 闭包。
      const holder: { current: AppMoment | null } = { current: null };
      setItems((prev) => {
        const found = prev.find((i) => i.id === moment.id);
        if (!found) return prev;
        holder.current = found;
        const nextLiked = !found.liked;
        const prevLikers = found.likers ?? [];
        const nextLikes = Math.max(0, found.likes + (nextLiked ? 1 : -1));
        const nextLikers = (
          nextLiked
            ? [myName, ...prevLikers.filter((n) => n !== myName)]
            : prevLikers.filter((n) => n !== myName)
        ).slice(0, nextLikes);
        const optimistic: AppMoment = {
          ...found,
          liked: nextLiked,
          likes: nextLikes,
          likers: nextLikers,
        };
        return prev.map((i) => (i.id === moment.id ? optimistic : i));
      });
      const prev = holder.current;
      if (!prev) return;
      const nextLiked = !prev.liked;
      try {
        const res = await likeMoment(moment.id, nextLiked);
        setItems((prevItems) =>
          prevItems.map((i) =>
            i.id === moment.id
              ? {
                  ...i,
                  liked: res.liked,
                  likes: res.likes,
                  likers: (res.liked
                    ? [myName, ...(i.likers ?? []).filter((n) => n !== myName)]
                    : (i.likers ?? []).filter((n) => n !== myName)
                  ).slice(0, res.likes),
                }
              : i,
          ),
        );
      } catch {
        const snapshot = prev;
        setItems((prevItems) => prevItems.map((i) => (i.id === moment.id ? snapshot : i)));
      }
    },
    [myName],
  );

  const onDelete = useCallback((moment: AppMoment) => {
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
  }, []);

  const openComposer = () => {
    setText('');
    setImageKey('');
    setPlace('');
    setMood('');
    setAttachment(null);
    setVisibility('public');
    setComposerOpen(true);
  };

  const pickAttachment = async (kind: DraftAttachment['kind']) => {
    try {
      const result = await launchImageLibraryAsync({
        mediaTypes: kind === 'image' ? ['images'] : ['videos'],
        base64: false,
        videoMaxDuration: 30,
      });
      if (result.canceled) return;
      const asset = result.assets?.[0];
      if (!asset) return;
      setAttachment({ kind, uri: asset.uri, durationMs: asset.duration ?? 0 });
    } catch {
      Alert.alert('没选上', '换一张图片或视频试试。');
    }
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
      // 自选媒体 / 可见范围后端暂无字段，只挂在本机乐观条目上；刷新后以服务端为准。
      const optimistic: AppMoment = {
        ...created,
        localUri: attachment?.uri,
        mediaKind: attachment?.kind,
        visibility,
      } as AppMoment;
      setItems((prev) => [optimistic, ...prev]);
      setComposerOpen(false);
      // 发表后回到顶部，第一条就是刚发的动态（与微信一致）
      requestAnimationFrame(() => listRef.current?.scrollToOffset({ offset: 0, animated: true }));
    } catch (err) {
      Alert.alert('没发出去', err instanceof Error ? err.message : '再试一次。');
    } finally {
      setPosting(false);
    }
  };

  const renderItem = useCallback(
    ({ item }: { item: AppMoment }) => (
      <MomentItem
        moment={item}
        cid={cid}
        authorName={item.author_kind === 'user' ? myName : herName}
        myName={myName}
        isMe={item.author_kind === 'user'}
        onLike={onLike}
        onDelete={onDelete}
      />
    ),
    [cid, myName, herName, onLike, onDelete],
  );

  const coverSource =
    characterImage(cid, 'life-dusk') ?? characterImage('default', 'life-dusk');

  const listHeader = (
    <View>
      <View style={styles.coverHeader}>
        <View style={[styles.coverWrap, { backgroundColor: P.block }]}>
          {coverSource ? (
            <Image source={coverSource} style={styles.coverImage} resizeMode="cover" />
          ) : null}
          <LinearGradient
            colors={['rgba(0,0,0,0.34)', 'rgba(0,0,0,0.02)', 'rgba(0,0,0,0.32)']}
            locations={[0, 0.45, 1]}
            style={styles.coverImage}
          />
          <Text style={[styles.coverName, { color: P.coverName }]} numberOfLines={1}>
            {herName}
          </Text>
        </View>
        <View style={[styles.coverAvatar, { backgroundColor: theme.surface }]}>
          <Avatar id={cid} name={herName} size={62} radius={4} slot="moment-cover" />
        </View>
      </View>
      <View style={{ height: 36 }} />
    </View>
  );

  const listEmpty = loading ? (
    <View style={styles.emptyBox}>
      <ActivityIndicator size="large" color={P.green} />
    </View>
  ) : error ? (
    <View style={styles.emptyBox}>
      <Text style={[styles.emptyTitle, { color: P.text }]}>她的朋友圈暂时没加载出来</Text>
      <Text style={[styles.emptyHint, { color: P.sub }]}>{error}</Text>
      <Pressable
        onPress={() => void load(true)}
        style={[styles.retryBtn, { borderColor: P.link }]}
      >
        <Text style={{ color: P.link, fontSize: 14 }}>再试一次</Text>
      </Pressable>
    </View>
  ) : (
    <View style={styles.emptyBox}>
      <Ionicons name="camera-outline" size={34} color={P.sub} />
      <Text style={[styles.emptyTitle, { color: P.text }]}>这里还静悄悄的</Text>
      <Text style={[styles.emptyHint, { color: P.sub }]}>点右上角相机，发第一条朋友圈</Text>
    </View>
  );

  const footer = loadingMore ? (
    <View style={styles.footerStatus}>
      <ActivityIndicator size="small" color={P.green} />
      <Text style={[styles.footerText, { color: P.sub }]}>正在翻更早的…</Text>
    </View>
  ) : loadMoreError ? (
    <Pressable
      onPress={() => void load(false)}
      hitSlop={8}
      accessibilityRole="button"
      accessibilityLabel="加载失败，点击重试"
      style={styles.retryFooter}
    >
      <Text style={[styles.footerText, { color: P.link }]}>加载失败，点击重试</Text>
    </Pressable>
  ) : (
    <></>
  );

  const iconColor = scrolled ? P.icon : '#FFFFFF';

  return (
    <View style={[styles.root, { backgroundColor: P.page }]}>
      <PaperBackdrop />
      <StatusBar style="dark" />
      <FlatList
        ref={listRef}
        data={items}
        renderItem={renderItem}
        keyExtractor={(item) => item.id}
        onScroll={onScroll}
        scrollEventThrottle={16}
        onEndReached={onEndReached}
        onEndReachedThreshold={0.4}
        ListHeaderComponent={listHeader}
        ListEmptyComponent={listEmpty}
        ListFooterComponent={footer}
        showsVerticalScrollIndicator={false}
        initialNumToRender={8}
        maxToRenderPerBatch={6}
        windowSize={5}
        removeClippedSubviews
        contentContainerStyle={styles.listContent}
        refreshControl={
          <RefreshControl
            refreshing={refreshing}
            onRefresh={onRefresh}
            tintColor={P.green}
            colors={[P.green]}
          />
        }
      />

      {/* 顶部悬浮栏：封面阶段白字，下滑后白底黑字 + 「朋友圈」 */}
      <View
        pointerEvents="box-none"
        style={[
          styles.topBar,
          { height: 48 + insets.top, paddingTop: insets.top },
          scrolled
            ? {
                backgroundColor: P.page,
                borderBottomColor: P.divider,
                borderBottomWidth: StyleSheet.hairlineWidth,
              }
            : null,
        ]}
      >
        <Pressable
          onPress={() => navigation.goBack()}
          hitSlop={10}
          accessibilityRole="button"
          accessibilityLabel="返回"
          style={styles.topBtn}
        >
          <Ionicons name="chevron-back" size={27} color={iconColor} />
        </Pressable>
        {scrolled ? (
          <Text style={[styles.topTitle, { color: P.text }]}>朋友圈</Text>
        ) : (
          <View />
        )}
        <Pressable
          onPress={openComposer}
          hitSlop={10}
          accessibilityRole="button"
          accessibilityLabel="发表动态"
          style={styles.topBtn}
        >
          <Ionicons name="camera-outline" size={25} color={iconColor} />
        </Pressable>
      </View>

      {/* 微信式全屏发表页 */}
      <Modal
        visible={composerOpen}
        animationType="slide"
        onRequestClose={() => setComposerOpen(false)}
      >
        <SafeAreaView edges={['top']} style={[styles.root, { backgroundColor: P.page, overflow: 'hidden' }]}>
          <PaperBackdrop />
          <View style={[styles.composeBar, { borderBottomColor: P.divider }]}>
            <Pressable
              onPress={() => setComposerOpen(false)}
              hitSlop={10}
              accessibilityRole="button"
              accessibilityLabel="取消"
            >
              <Text style={[styles.cancelText, { color: P.text }]}>取消</Text>
            </Pressable>
            <Pressable
              onPress={() => void post()}
              disabled={!text.trim() || posting}
              accessibilityRole="button"
              accessibilityLabel="发表"
              style={[
                styles.publishBtn,
                {
                  backgroundColor: P.page,
                  borderColor: P.green,
                  opacity: text.trim() && !posting ? 1 : 0.45,
                },
              ]}
            >
              <Text style={[styles.publishText, { color: theme.accent }]}>{posting ? '发表中…' : '发表'}</Text>
            </Pressable>
          </View>
          <KeyboardAvoidingView
            behavior={Platform.OS === 'ios' ? 'padding' : undefined}
            style={{ flex: 1 }}
          >
            <ScrollView
              contentContainerStyle={styles.composeBody}
              keyboardShouldPersistTaps="handled"
              showsVerticalScrollIndicator={false}
            >
              <TextInput
                ref={composerInputRef}
                value={text}
                onChangeText={setText}
                placeholder="这一刻的想法..."
                placeholderTextColor={P.placeholder}
                multiline
                maxLength={1000}
                style={[styles.composeInput, { color: P.text }]}
              />

              <Text style={[styles.composeLabel, { color: P.sub }]}>配图（无脸生活场景）</Text>
              <View style={styles.imageRow}>
                {IMAGE_OPTIONS.map((opt) => {
                  const source = characterImage(cid, opt.key);
                  const active = imageKey === opt.key;
                  return (
                    <Pressable
                      key={opt.key}
                      onPress={() => setImageKey(active ? '' : opt.key)}
                      accessibilityRole="button"
                      accessibilityLabel={`配图 ${opt.label}`}
                      style={styles.imagePick}
                    >
                      <View
                        style={[
                          styles.imagePickBox,
                          {
                            borderColor: active ? P.green : P.inputBorder,
                            borderWidth: active ? 2 : 1,
                          },
                        ]}
                      >
                        {source ? (
                          <Image source={source} style={styles.imagePickImg} resizeMode="cover" />
                        ) : (
                          <View style={[styles.imagePickImg, { backgroundColor: P.block }]} />
                        )}
                        {active ? (
                          <View style={[styles.pickCheck, { backgroundColor: P.green }]}>
                            <Ionicons name="checkmark" size={12} color="#FFFFFF" />
                          </View>
                        ) : null}
                      </View>
                      <Text style={[styles.imagePickLabel, { color: P.sub }]}>{opt.label}</Text>
                    </Pressable>
                  );
                })}
              </View>

              <Text style={[styles.composeLabel, { color: P.sub }]}>
                自选图片 / 视频（仅本机预览，不同步服务器）
              </Text>
              <View style={styles.imageRow}>
                <Pressable
                  onPress={() => void pickAttachment('image')}
                  accessibilityRole="button"
                  accessibilityLabel="选择图片"
                  style={styles.imagePick}
                >
                  <View style={[styles.imagePickBox, { borderColor: P.inputBorder, borderWidth: 1 }]}>
                    {attachment?.kind === 'image' ? (
                      <Image source={{ uri: attachment.uri }} style={styles.imagePickImg} resizeMode="cover" />
                    ) : (
                      <View style={[styles.imagePickImg, styles.pickIconBox]}>
                        <Ionicons name="image-outline" size={26} color={P.sub} />
                      </View>
                    )}
                  </View>
                  <Text style={[styles.imagePickLabel, { color: P.sub }]}>图片</Text>
                </Pressable>
                <Pressable
                  onPress={() => void pickAttachment('video')}
                  accessibilityRole="button"
                  accessibilityLabel="选择视频"
                  style={styles.imagePick}
                >
                  <View style={[styles.imagePickBox, { borderColor: P.inputBorder, borderWidth: 1 }]}>
                    {attachment?.kind === 'video' ? (
                      <View style={[styles.imagePickImg, styles.pickIconBox]}>
                        <Ionicons name="play-circle" size={28} color={P.sub} />
                      </View>
                    ) : (
                      <View style={[styles.imagePickImg, styles.pickIconBox]}>
                        <Ionicons name="videocam-outline" size={26} color={P.sub} />
                      </View>
                    )}
                  </View>
                  <Text style={[styles.imagePickLabel, { color: P.sub }]}>视频</Text>
                </Pressable>
                {attachment ? (
                  <Pressable onPress={() => setAttachment(null)} style={styles.imagePick}>
                    <View style={[styles.imagePickBox, { borderColor: P.inputBorder, borderWidth: 1 }]}>
                      <View style={[styles.imagePickImg, styles.pickIconBox]}>
                        <Ionicons name="trash-outline" size={22} color={P.sub} />
                      </View>
                    </View>
                    <Text style={[styles.imagePickLabel, { color: P.sub }]}>移除</Text>
                  </Pressable>
                ) : null}
              </View>

              <View style={[styles.composeRow, { borderTopColor: P.divider }]}>
                <Ionicons name="eye-outline" size={19} color={P.sub} />
                {VISIBILITY_OPTIONS.map((opt) => (
                  <Pressable
                    key={opt.value}
                    onPress={() => setVisibility(opt.value)}
                    accessibilityRole="button"
                    accessibilityLabel={`可见范围 ${opt.label}`}
                    style={styles.visibilityChip}
                  >
                    <Ionicons
                      name={visibility === opt.value ? 'radio-button-on' : 'radio-button-off'}
                      size={15}
                      color={P.link}
                    />
                    <Text style={[styles.composeRowInput, { color: P.text, flex: 0 }]}>{opt.label}</Text>
                  </Pressable>
                ))}
              </View>

              <View style={[styles.composeRow, { borderTopColor: P.divider }]}>
                <Ionicons name="location-outline" size={19} color={P.sub} />
                <TextInput
                  value={place}
                  onChangeText={setPlace}
                  placeholder="所在位置"
                  placeholderTextColor={P.placeholder}
                  style={[styles.composeRowInput, { color: P.link }]}
                />
              </View>
              <View style={[styles.composeRow, { borderTopColor: P.divider }]}>
                <Ionicons name="happy-outline" size={19} color={P.sub} />
                <TextInput
                  value={mood}
                  onChangeText={setMood}
                  placeholder="这一刻的心情"
                  placeholderTextColor={P.placeholder}
                  style={[styles.composeRowInput, { color: P.text }]}
                />
              </View>
            </ScrollView>
          </KeyboardAvoidingView>
        </SafeAreaView>
      </Modal>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  listContent: { paddingBottom: 80 },

  coverHeader: { height: COVER_H, width: '100%', position: 'relative' },
  coverWrap: { height: COVER_H, width: '100%', overflow: 'hidden' },
  coverImage: { position: 'absolute', top: 0, left: 0, right: 0, bottom: 0 },
  coverName: {
    position: 'absolute',
    right: 90,
    bottom: 12,
    fontSize: 18,
    fontWeight: '600',
    fontFamily: serifFamily,
    letterSpacing: 1.5,
    textShadowColor: 'rgba(0,0,0,0.35)',
    textShadowRadius: 4,
    textShadowOffset: { width: 0, height: 1 },
  },
  coverAvatar: {
    position: 'absolute',
    right: 16,
    bottom: -26,
    padding: 2,
    borderRadius: 6,
  },

  topBar: {
    position: 'absolute',
    top: 0,
    left: 0,
    right: 0,
    height: 48,
    paddingHorizontal: 6,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    zIndex: 20,
  },
  topBtn: {
    width: 44,
    height: 44,
    alignItems: 'center',
    justifyContent: 'center',
  },
  topTitle: { fontSize: 18, fontWeight: '600', fontFamily: serifFamily, letterSpacing: 1.5 },

  emptyBox: {
    alignItems: 'center',
    paddingVertical: 64,
    paddingHorizontal: 32,
    gap: 8,
  },
  emptyTitle: { fontSize: 16, fontWeight: '500', marginTop: 6 },
  emptyHint: { fontSize: 13.5, textAlign: 'center', lineHeight: 20 },
  retryBtn: {
    marginTop: 10,
    paddingHorizontal: 18,
    paddingVertical: 8,
    borderRadius: 4,
    borderWidth: StyleSheet.hairlineWidth,
  },
  footerStatus: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
    paddingVertical: 18,
  },
  retryFooter: {
    minHeight: 44,
    alignItems: 'center',
    justifyContent: 'center',
    paddingVertical: 12,
  },
  footerText: { fontSize: 12.5 },

  composeBar: {
    height: 48,
    paddingHorizontal: 16,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    borderBottomWidth: StyleSheet.hairlineWidth,
  },
  cancelText: { fontSize: 15.5 },
  publishBtn: {
    paddingHorizontal: 14,
    height: 32,
    borderRadius: 4,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  publishText: { fontSize: 14.5, fontWeight: '600' },
  composeBody: { paddingHorizontal: 16, paddingTop: 14, paddingBottom: 48 },
  composeInput: {
    minHeight: 110,
    fontSize: 16,
    lineHeight: 24,
    paddingVertical: 0,
    textAlignVertical: 'top',
  },
  composeLabel: { fontSize: 12.5, marginTop: 18, marginBottom: 8 },
  imageRow: { flexDirection: 'row', gap: 10 },
  imagePick: { width: 82, alignItems: 'center', gap: 4 },
  imagePickBox: {
    width: 82,
    height: 82,
    borderRadius: 3,
    borderWidth: 2,
    padding: 2,
  },
  imagePickImg: { width: '100%', height: '100%', borderRadius: 2 },
  pickCheck: {
    position: 'absolute',
    right: 4,
    bottom: 4,
    width: 18,
    height: 18,
    borderRadius: 9,
    alignItems: 'center',
    justifyContent: 'center',
  },
  imagePickLabel: { fontSize: 11 },
  pickIconBox: { alignItems: 'center', justifyContent: 'center' },
  visibilityChip: { flexDirection: 'row', alignItems: 'center', gap: 5, paddingRight: 14 },
  composeRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    marginTop: 18,
    paddingTop: 14,
    borderTopWidth: StyleSheet.hairlineWidth,
  },
  composeRowInput: { flex: 1, fontSize: 15, paddingVertical: 4 },
});
