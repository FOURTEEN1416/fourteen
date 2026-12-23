/**
 * 她的生活 ·「此刻」段（连续页的第一块，不自带滚动容器）。
 *
 * 内容：首屏整幅立绘世界舞台（WorldDashboard + 原生 OpenGL LiveStageNative 网格形变与实时光照），
 * 周围参数为苹果式无容器透明悬浮文字，底部名字/一句话/「去找她」均直接悬浮于舞台纸底上；
 * 生活流 / 关系星图等其余模块由外层页面排在首屏舞台之下。
 *
 * 数据链：GET /presence/{cid} → 不可用时降级 GET /world/{cid}/now 拼人话 →
 * 再不行只留兜底。状态 / 趋势 / 画像由外层页面加载后传入仪表盘。
 */

import React, { useCallback, useEffect, useState } from 'react';
import { StyleSheet, View } from 'react-native';

import { getNow } from '../../api/appApi';
import { ApiError, request } from '../../api/client';
import type { AppPresence, CharacterPhotoKey, StatusCenter, WorldNow } from '../../shared/contracts';
import type { PsychSnapshot } from '../../api/insightApi';
import type { EmotionTrendPoint } from '../me/insightModel';
import { ErrorState, Skeleton } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { space } from '../../theme/tokens';
import { light as lightHaptic } from '../../lib/haptics';

import { WorldDashboard } from './WorldDashboard';

const V1 = '/api/app/v1';

/** 本屏归一化后的此刻视图：人话字段 + 世界此刻原始返回（供仪表盘取真实数值）。 */
interface PresenceView {
  sentence: string;
  place: string;
  moodWord: string;
  energyWord: string;
  photoKey: CharacterPhotoKey | null;
  ts: number;
  source: 'presence' | 'now' | 'fallback';
  now: WorldNow | null;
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
  status: StatusCenter | null;
  miniTrend: EmotionTrendPoint[];
  snapshot: PsychSnapshot | null;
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
    now: null,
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
    now,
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
    now: null,
  };
}

export default function NowView({
  cid,
  name,
  refreshKey = 0,
  status,
  miniTrend,
  snapshot,
  onOpenChat,
}: Props) {
  const { theme } = useTheme();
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

  const handleOpen = () => {
    void lightHaptic().then(onOpenChat);
  };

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

  return (
    <View style={styles.wrap}>
      <WorldDashboard
        cid={cid}
        name={name}
        status={status}
        miniTrend={miniTrend}
        snapshot={snapshot}
        now={presence.now}
        sentence={presence.sentence}
        place={presence.place}
        moodWord={presence.moodWord}
        energyWord={presence.energyWord}
        onOpenChat={handleOpen}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { gap: space.md },
  heroBlock: { aspectRatio: 4 / 3, width: '100%' },
  skeletonLines: { gap: space.sm, paddingHorizontal: space.lg },
});
