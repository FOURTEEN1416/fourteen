/**
 * 通话详情页（1.8.0，路径 /calls/:id）：单次通话明细，可重拨或删除记录。
 * 重拨：语音 → /call/{cid}，视频 → /video-call/{cid}（既有通话路由）。
 */

import React, { useCallback, useState } from 'react';
import { Alert, Pressable, StyleSheet, Text, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { AppBar, ErrorState, Loading, PrimaryButton } from '../../components/ui';
import {
  deleteCall,
  formatCallDuration,
  formatCallTime,
  getCall,
  redialCall,
  type CallRecord,
  type CallResult,
} from '../../api/chatManageApi';
import { useAppNavigate } from '../../navigation/appNavigate';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

const RESULT_LABEL: Record<CallResult, string> = {
  completed: '已接通',
  missed: '未接',
  failed: '失败',
  rejected: '已拒',
};

const DIRECTION_LABEL: Record<string, string> = {
  incoming: '来电',
  outgoing: '拨出',
  in: '来电',
  out: '拨出',
};

export default function CallDetailScreen({
  callId,
  onBack,
}: {
  callId: string;
  onBack: () => void;
}) {
  const { theme, type } = useTheme();
  const go = useAppNavigate();
  const [record, setRecord] = useState<CallRecord | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await getCall(callId);
      setRecord(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : '通话详情没拉到');
    } finally {
      setLoading(false);
    }
  }, [callId]);

  React.useEffect(() => {
    void load();
  }, [load]);

  const redial = () => {
    if (!record) return;
    void redialCall(record.id).catch(() => undefined);
    if (record.kind === 'video') go(`/video-call/${record.character_id}`);
    else go(`/call/${record.character_id}`);
  };

  const removeRecord = () => {
    Alert.alert('删除通话记录', '这条通话记录会被删除，不影响聊天记录。', [
      { text: '取消', style: 'cancel' },
      {
        text: '删除',
        style: 'destructive',
        onPress: () => {
          void deleteCall(callId)
            .then(() => onBack())
            .catch((err) => Alert.alert('没删掉', err instanceof Error ? err.message : '再试一次'));
        },
      },
    ]);
  };

  if (loading) return <Loading label="正在加载详情" />;
  if (error || !record) return <ErrorState message={error ?? '记录不存在'} onRetry={() => void load()} />;

  const missed = record.result !== 'completed';

  return (
    <View style={styles.root}>
      <AppBar title="通话详情" onBack={onBack} />

      <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
        <View style={[styles.avatar, { backgroundColor: theme.surface2 }]}>
          <Ionicons
            name={record.kind === 'video' ? 'videocam' : 'call'}
            size={26}
            color={missed ? theme.danger : theme.brand}
          />
        </View>
        <Text style={[type.nav, { color: theme.text, textAlign: 'center' }]}>{record.name}</Text>
        <Text style={[type.meta, { color: theme.text3, textAlign: 'center' }]}>
          {record.kind === 'video' ? '视频通话' : '语音通话'} · {DIRECTION_LABEL[record.direction] ?? record.direction}
        </Text>

        <View style={styles.rows}>
          <View style={styles.row}>
            <Text style={[type.meta, { color: theme.text3 }]}>时间</Text>
            <Text style={[type.meta, { color: theme.text }]}>{formatCallTime(record.started_at)}</Text>
          </View>
          <View style={styles.row}>
            <Text style={[type.meta, { color: theme.text3 }]}>时长</Text>
            <Text style={[type.meta, { color: theme.text }]}>
              {record.result === 'completed' ? formatCallDuration(record.duration_ms) : '—'}
            </Text>
          </View>
          <View style={styles.row}>
            <Text style={[type.meta, { color: theme.text3 }]}>结果</Text>
            <Text style={[type.meta, { color: missed ? theme.danger : theme.text }]}>
              {RESULT_LABEL[record.result] ?? record.result}
            </Text>
          </View>
        </View>
      </View>

      <View style={styles.footer}>
        <PrimaryButton label={record.kind === 'video' ? '重新视频通话' : '重新语音通话'} onPress={redial} />
        <Pressable onPress={removeRecord} hitSlop={8} accessibilityRole="button" style={styles.delete}>
          <Text style={[type.meta, { color: theme.danger }]}>删除这条记录</Text>
        </Pressable>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, paddingHorizontal: space.lg },
  card: {
    marginTop: space.md,
    padding: space.lg,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    gap: space.sm,
  },
  avatar: {
    width: 56,
    height: 56,
    borderRadius: radius.avatar,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: space.xs,
  },
  rows: { alignSelf: 'stretch', marginTop: space.md, gap: space.sm },
  row: { flexDirection: 'row', justifyContent: 'space-between' },
  footer: { marginTop: space.xl, gap: space.md, alignItems: 'center' },
  delete: { paddingVertical: space.sm },
});
