/**
 * 她的生活 ·「此刻」段（连续页的第一块，不自带滚动容器）。
 *
 * 内容：一张无脸生活照 + 一句人话 + 唯一的主操作（去找她）。
 * 生活照下面的「今天」「她身边的人」由外层页面接着排，所以这里不画分隔条、不做 Tab。
 *
 * 数据链：GET /presence/{cid} → 不可用时降级 GET /world/{cid}/now 拼人话 →
 * 再不行只留一张生活照与一句兜底。本屏不出现心情/精力数值、需要项、进度条、仪表盘。
 */

import React, { useCallback, useEffect, useState } from 'react';
import { Image, StyleSheet, Text, View } from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';

import { getNow } from '../../api/appApi';
import { ApiError, request } from '../../api/client';
import type { AppPresence, CharacterPhotoKey, WorldNow } from '../../shared/contracts';
import { ErrorState, PrimaryButton, Skeleton } from '../../components/ui';
import { Avatar } from '../../components/Avatar';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';
import { characterImage } from '../../lib/characterImage';

const V1 = '/api/app/v1';

/** 本屏归一化后的此刻视图：全部是人话字段，不带任何数值指标。 */
interface PresenceView {
  sentence: string;
  place: string;
  moodWord: string;
  energyWord: string;
  photoKey: CharacterPhotoKey | null;
  ts: number;
  source: 'presence' | 'now' | 'fallback';
}

type LoadState =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'ready'; presence: PresenceView };

interface Props {
  cid: string;
  name: string;
  /** 外层下拉刷新的令牌 */
  refreshKey?: number;
  onOpenChat: () => void;
}

function isOffline(err: unknown): boolean {
  return err instanceof ApiError && err.code === 'APP_OFFLINE';
}

function presenceFromApp(p: AppPresence): PresenceView {
  return {
    sentence: p.sentence,
    place: p.place,
    moodWord: p.mood_word,
    energyWord: p.energy_word,
    photoKey: p.photo_key,
    ts: p.ts,
    source: 'presence',
  };
}

function presenceFromNow(now: WorldNow): PresenceView {
  return {
    sentence: now.action.text,
    place: now.place.name,
    moodWord: now.mood.label,
    energyWord: '',
    photoKey: null,
    ts: now.ts,
    source: 'now',
  };
}

function fallbackPresence(): PresenceView {
  return {
    sentence: '她在忙自己的事',
    place: '',
    moodWord: '',
    energyWord: '',
    photoKey: null,
    ts: 0,
    source: 'fallback',
  };
}

export default function NowView({ cid, name, refreshKey = 0, onOpenChat }: Props) {
  const { theme, type } = useTheme();
  const [state, setState] = useState<LoadState>({ status: 'loading' });

  const load = useCallback(async () => {
    setState({ status: 'loading' });
    let presenceErr: unknown = null;
    try {
      let view: PresenceView;
      try {
        view = presenceFromApp(await request<AppPresence>(`${V1}/presence/${encodeURIComponent(cid)}`));
      } catch (err) {
        presenceErr = err;
        try {
          view = presenceFromNow(await getNow(cid));
        } catch (nowErr) {
          // 连不上服务器才走错误态；404 一类降级到兜底人话，不打断阅读
          if (isOffline(presenceErr) || isOffline(nowErr)) {
            throw presenceErr instanceof ApiError ? presenceErr : nowErr;
          }
          view = fallbackPresence();
        }
      }
      setState({ status: 'ready', presence: view });
    } catch (err) {
      const message = err instanceof ApiError ? err.message : '她现在没回应，稍后再看';
      setState({ status: 'error', message });
    }
  }, [cid]);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  if (state.status === 'loading') {
    return (
      <View style={styles.wrap}>
        <View style={[styles.heroBlock, { backgroundColor: theme.surface2 }]} />
        <View style={styles.skeletonLines}>
          <Skeleton height={18} width="82%" />
          <Skeleton height={13} width="55%" />
        </View>
      </View>
    );
  }

  if (state.status === 'error') {
    return (
      <View style={styles.wrap}>
        <ErrorState message={state.message} onRetry={load} />
      </View>
    );
  }

  const { presence } = state;
  // 只认无脸场景图（life-*）；真人脸素材一律不出镜，退回信息卡。
  const photoSource =
    presence.photoKey && presence.photoKey.startsWith('life-')
      ? characterImage(cid, presence.photoKey)
      : null;
  const initialChar = name.trim() ? name.trim().slice(0, 1) : '她';
  const subLine = presence.place && !presence.sentence.includes(presence.place) ? presence.place : '';

  return (
    <View style={styles.wrap}>
      <View style={styles.hero}>
        {photoSource ? (
          <Image source={photoSource} style={styles.heroImage} resizeMode="cover" />
        ) : (
          <View style={[styles.heroFallback, { backgroundColor: theme.her }]}>
            <Text style={[type.title, { color: theme.surface, fontSize: 40 }]}>{initialChar}</Text>
          </View>
        )}
        <LinearGradient
          style={StyleSheet.absoluteFill}
          start={{ x: 0, y: 0 }}
          end={{ x: 0, y: 1 }}
          colors={['transparent', theme.overlay]}
        />
        <View style={styles.heroLabel}>
          <Avatar id={cid} name={name} size={24} />
          <Text style={[type.meta, { color: theme.surface }]}>{`${name} · 刚刚`}</Text>
        </View>
      </View>

      <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
        <Text style={[styles.eyebrow, type.meta, { color: theme.text3 }]}>此刻</Text>
        <Text style={[type.body, { color: theme.text, fontSize: 18, lineHeight: 25, fontWeight: '600' }]}>
          {presence.sentence}
        </Text>
        {subLine ? (
          <Text
            style={[type.meta, { color: theme.text2, fontSize: 13, lineHeight: 18, marginTop: space.xs }]}
            numberOfLines={1}
          >
            {subLine}
          </Text>
        ) : null}
        {presence.moodWord || presence.energyWord ? (
          <Text style={[type.meta, { color: theme.text3, marginTop: space.sm }]} numberOfLines={1}>
            {[presence.moodWord, presence.energyWord].filter(Boolean).join(' · ')}
          </Text>
        ) : null}
      </View>

      <View style={styles.action}>
        <PrimaryButton label="去找她" onPress={onOpenChat} />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { gap: space.md },
  heroBlock: { aspectRatio: 4 / 3, width: '100%' },
  skeletonLines: { gap: space.sm, paddingHorizontal: space.lg },
  hero: { width: '100%', aspectRatio: 4 / 3, overflow: 'hidden' },
  heroImage: { width: '100%', height: '100%' },
  heroFallback: { width: '100%', height: '100%', alignItems: 'center', justifyContent: 'center' },
  heroLabel: {
    position: 'absolute',
    left: space.lg,
    bottom: space.md,
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    paddingRight: 10,
    paddingVertical: 4,
    borderRadius: radius.pill,
    backgroundColor: 'rgba(20,15,10,0.28)',
  },
  card: {
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    padding: space.lg,
    marginHorizontal: space.lg,
  },
  action: { paddingHorizontal: space.lg },
  eyebrow: { letterSpacing: 1.2, marginBottom: space.xs },
});