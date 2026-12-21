/**
 * 成就墙（1.8.0，路径 /me/achievements）。
 *
 * 已解锁：图标 + 标题 + 描述 + 解锁时间；未解锁：灰底，有进度就画进度条。
 * 数据只读 insightApi；空态给人话说明，不造假成就。
 */

import React, { useCallback, useEffect, useState } from 'react';
import { ScrollView, StyleSheet, Text, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { ApiError } from '../../api/client';
import { getAchievements, type Achievement } from '../../api/insightApi';
import { AppBar, Card, EmptyState, ErrorState, Loading, Screen } from '../../components/ui';
import { activeCharacterId } from '../../store/appStore';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

function unlockDate(ts: number): string {
  if (!ts) return '';
  const d = new Date(ts * 1000);
  return `${d.getMonth() + 1}月${d.getDate()}日`;
}

export default function AchievementsScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const [items, setItems] = useState<Achievement[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  /** 后端回 ERR_CHARACTER 且本机没有可选角色 id：按「未选择角色」空态承接，不算加载失败。 */
  const [noCharacter, setNoCharacter] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    setNoCharacter(false);
    const cid = activeCharacterId();
    try {
      const res = await getAchievements(cid || undefined);
      setItems(res.achievements ?? []);
    } catch (err) {
      if (err instanceof ApiError && err.code === 'ERR_CHARACTER' && !cid) {
        setNoCharacter(true);
      } else {
        setError(err instanceof Error ? err.message : '成就暂时读不到');
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const unlocked = items.filter((a) => a.unlocked_at > 0);
  const locked = items.filter((a) => !(a.unlocked_at > 0));

  return (
    <Screen padded={false}>
      <AppBar title="成就墙" onBack={onBack} />
      {loading ? (
        <Loading />
      ) : error ? (
        <ErrorState message={error} onRetry={load} />
      ) : noCharacter ? (
        <EmptyState title="还没有绑定角色" description="选好角色后，再来看看成就" />
      ) : items.length === 0 ? (
        <EmptyState title="还没有成就" description="多聊多相处，一起攒下第一个" />
      ) : (
        <ScrollView contentContainerStyle={styles.body} showsVerticalScrollIndicator={false}>
          {unlocked.length > 0 ? (
            <>
              <Text style={[styles.section, type.meta, { color: theme.text3 }]}>已解锁</Text>
              <View style={styles.grid}>
                {unlocked.map((item) => (
                  <Card key={item.id} style={styles.tile}>
                    <Ionicons
                      name={(item.icon as keyof typeof Ionicons.glyphMap) || 'ribbon'}
                      size={26}
                      color={theme.her}
                    />
                    <Text style={[type.body, { color: theme.text, fontWeight: '600', marginTop: space.sm }]} numberOfLines={1}>
                      {item.title}
                    </Text>
                    <Text style={[type.meta, { color: theme.text2, marginTop: 2 }]} numberOfLines={2}>
                      {item.description}
                    </Text>
                    <Text style={[type.meta, { color: theme.text3, marginTop: space.xs }]}>{unlockDate(item.unlocked_at)}</Text>
                  </Card>
                ))}
              </View>
            </>
          ) : null}

          {locked.length > 0 ? (
            <>
              <Text style={[styles.section, type.meta, { color: theme.text3 }]}>未解锁</Text>
              <View style={styles.grid}>
                {locked.map((item) => {
                  const progress =
                    item.progress != null && item.threshold
                      ? Math.min(100, Math.round((item.progress / item.threshold) * 100))
                      : null;
                  return (
                    <Card key={item.id} style={styles.tileLocked}>
                      <Ionicons
                        name={(item.icon as keyof typeof Ionicons.glyphMap) || 'lock-closed-outline'}
                        size={26}
                        color={theme.text3}
                      />
                      <Text style={[type.body, { color: theme.text, fontWeight: '600', marginTop: space.sm }]} numberOfLines={1}>
                        {item.title}
                      </Text>
                      <Text style={[type.meta, { color: theme.text2, marginTop: 2 }]} numberOfLines={2}>
                        {item.description}
                      </Text>
                      {progress != null ? (
                        <View style={[styles.track, { backgroundColor: theme.surfaceAlt }]}>
                          <View style={[styles.fill, { width: `${progress}%`, backgroundColor: theme.accent }]} />
                        </View>
                      ) : null}
                    </Card>
                  );
                })}
              </View>
            </>
          ) : null}
        </ScrollView>
      )}
    </Screen>
  );
}

const styles = StyleSheet.create({
  body: { paddingHorizontal: space.lg, paddingTop: space.md, paddingBottom: 80, gap: space.sm },
  section: { marginTop: space.md, marginBottom: space.xs, letterSpacing: 0.4 },
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: space.md },
  tile: { width: '47%', gap: 2 },
  tileLocked: { width: '47%', gap: 2, opacity: 0.55 },
  track: { height: 6, borderRadius: radius.pill, overflow: 'hidden', marginTop: space.sm },
  fill: { height: '100%', borderRadius: radius.pill },
});
