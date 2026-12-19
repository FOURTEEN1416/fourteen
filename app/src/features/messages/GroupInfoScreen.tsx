/**
 * 群信息页（1.8.0 P0-4），文件位置 app/src/features/messages/GroupInfoScreen.tsx。
 *
 * 本页为消息栈内内嵌渲染，不对应独立栈路由路径。
 *
 * 能力：
 * - 群名展示与改名保存（PATCH /groups/{room_id}）；
 * - 成员列表（头像 + 名字，群主标记）；成员数；可手动刷新成员；
 * - 导出聊天记录：GET /groups/{room_id}/export → Markdown 文件 + 系统分享；
 * - 退群：二次确认后 DELETE /groups/{room_id}/members/me，成功返回上一页。
 *
 * 资料接口未就位时，成员回退 bootstrap 本机列表；错误在页内说明，不崩。
 */

import React, { useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import {
  canLeaveGroup,
  getGroup,
  getGroupMembers,
  leaveGroup,
  renameGroup,
  type GroupMemberInfo,
} from '../../api/groupApi';
import { PrimaryButton, Screen, Skeleton } from '../../components/ui';
import { exportGroupAndShare } from './chatThreadActions';
import { PortraitAvatar } from './PortraitAvatar';
import { useApp } from '../../store/appStore';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

export interface GroupInfoScreenProps {
  roomId: string;
  title: string;
  onBack: () => void;
}

export default function GroupInfoScreen({ roomId, title, onBack }: GroupInfoScreenProps) {
  const { theme, type } = useTheme();
  const boot = useApp((s) => s.boot);
  const bootRef = useRef(boot);
  bootRef.current = boot;

  const [members, setMembers] = useState<GroupMemberInfo[]>([]);
  const [owner, setOwner] = useState('');
  const [draftName, setDraftName] = useState(title);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [leaving, setLeaving] = useState(false);
  const [refreshingMembers, setRefreshingMembers] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError(null);
    getGroup(roomId)
      .then((group) => {
        if (!alive) return;
        setMembers(group.members ?? []);
        setOwner(group.owner ?? '');
        setDraftName(group.name || title);
      })
      .catch(() => {
        // 资料接口缺失：回退 bootstrap 本机成员 id / 名字，页面仍可浏览。
        const current = bootRef.current;
        const room = current?.groups.find((g) => g.room_id === roomId);
        const fallback: GroupMemberInfo[] = (room?.member_ids ?? []).map((cid) => ({
          character_id: cid,
          name: current?.characters.find((c) => c.id === cid)?.name ?? cid,
        }));
        if (!alive) return;
        setMembers(fallback);
        setDraftName(room?.name ?? title);
        setError('群资料没连上，成员以本机列表为准');
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [roomId, title]);

  const saveName = async () => {
    const name = draftName.trim();
    if (!name || saving) return;
    setSaving(true);
    setError(null);
    try {
      const group = await renameGroup(roomId, name);
      setMembers(group.members ?? []);
      setOwner(group.owner ?? '');
      setDraftName(group.name || name);
    } catch (err) {
      setError(err instanceof Error ? err.message : '改名没保存上，再试一次');
    } finally {
      setSaving(false);
    }
  };

  const refreshMembers = async () => {
    if (refreshingMembers) return;
    setRefreshingMembers(true);
    setError(null);
    try {
      const res = await getGroupMembers(roomId);
      setMembers(res.members ?? []);
    } catch (err) {
      setError(err instanceof Error ? err.message : '成员刷新没接上，再试一次');
    } finally {
      setRefreshingMembers(false);
    }
  };

  const doExport = async () => {
    if (exporting) return;
    setExporting(true);
    try {
      await exportGroupAndShare(roomId, 'md');
    } catch (err) {
      Alert.alert('导出没成功', err instanceof Error ? err.message : '再试一次');
    } finally {
      setExporting(false);
    }
  };

  const askLeave = () => {
    Alert.alert('退出群聊', '退群后不再收到这个群的消息，确定退出？', [
      { text: '取消', style: 'cancel' },
      {
        text: '退出',
        style: 'destructive',
        onPress: () => void doLeave(),
      },
    ]);
  };

  const doLeave = async () => {
    if (!canLeaveGroup({ confirmed: true, leaving })) return;
    setLeaving(true);
    try {
      await leaveGroup(roomId);
      onBack();
    } catch (err) {
      setError(err instanceof Error ? err.message : '退群没成功，再试一次');
      setLeaving(false);
    }
  };

  return (
    <Screen padded={false} paperCalm>
      <View style={styles.header}>
        <Pressable onPress={onBack} hitSlop={12} accessibilityRole="button" accessibilityLabel="返回">
          <Ionicons name="chevron-back" size={26} color={theme.text} />
        </Pressable>
        <Text style={[type.nav, { color: theme.text, flex: 1 }]}>群信息</Text>
        <View style={styles.headerSide} />
      </View>

      {loading ? (
        <View style={styles.body}>
          <Skeleton height={20} width="50%" />
          <Skeleton height={56} width="100%" />
          <Skeleton height={56} width="100%" />
        </View>
      ) : (
        <ScrollView contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled">
          <Text style={[type.meta, { color: theme.textDim, marginBottom: space.xs }]}>群名称</Text>
          <View style={styles.nameRow}>
            <TextInput
              value={draftName}
              onChangeText={setDraftName}
              placeholder="给她们起个名字"
              placeholderTextColor={theme.text3}
              maxLength={40}
              style={[
                styles.nameInput,
                type.body,
                { color: theme.text, backgroundColor: theme.surfaceAlt, borderColor: theme.hair },
              ]}
            />
            <Pressable
              onPress={() => void saveName()}
              disabled={saving || !draftName.trim()}
              accessibilityRole="button"
              accessibilityLabel="保存群名"
              style={[
                styles.saveBtn,
                {
                  borderColor: theme.accent,
                  opacity: saving || !draftName.trim() ? 0.45 : 1,
                },
              ]}
            >
              <Text style={[type.meta, { color: theme.accent, fontWeight: '600' }]}>
                {saving ? '保存中…' : '保存'}
              </Text>
            </Pressable>
          </View>

          <View style={styles.memberCountRow}>
            <Text style={[type.meta, { color: theme.textDim }]}>{members.length} 位成员</Text>
            <Pressable
              onPress={() => void refreshMembers()}
              disabled={refreshingMembers}
              accessibilityRole="button"
              accessibilityLabel="刷新成员"
              accessibilityState={{ disabled: refreshingMembers }}
              style={styles.refreshBtn}
            >
              {refreshingMembers ? (
                <ActivityIndicator size="small" color={theme.accent} />
              ) : (
                <Ionicons name="refresh-outline" size={16} color={theme.accent} />
              )}
              <Text style={[type.meta, { color: theme.accent, fontWeight: '600' }]}>刷新成员</Text>
            </Pressable>
          </View>

          {members.map((member) => (
            <View key={member.character_id} style={styles.memberRow}>
              <PortraitAvatar cid={member.character_id} name={member.name} size={40} />
              <Text style={[type.body, { color: theme.text, flex: 1 }]} numberOfLines={1}>
                {member.name}
              </Text>
              {owner && member.character_id === owner ? (
                <View style={[styles.ownerTag, { borderColor: theme.her }]}>
                  <Text style={[type.meta, { color: theme.her, fontSize: 11 }]}>群主</Text>
                </View>
              ) : null}
            </View>
          ))}

          {error ? (
            <Text style={[type.meta, { color: theme.danger, marginTop: space.md }]}>{error}</Text>
          ) : null}

          <Pressable
            onPress={() => void doExport()}
            disabled={exporting}
            accessibilityRole="button"
            accessibilityLabel="导出聊天记录"
            accessibilityState={{ disabled: exporting }}
            style={[styles.exportRow, { borderColor: theme.line }]}
          >
            <Ionicons name="download-outline" size={20} color={theme.accent} />
            <View style={styles.exportText}>
              <Text style={[type.body, { color: theme.text }]}>
                {exporting ? '导出中…' : '导出聊天记录'}
              </Text>
              <Text style={[type.meta, { color: theme.textDim }]}>导出成 Markdown 再分享</Text>
            </View>
            <Ionicons name="chevron-forward" size={18} color={theme.text3} />
          </Pressable>

          <View style={styles.footer}>
            <PrimaryButton
              label={leaving ? '退出中…' : '退出群聊'}
              disabled={leaving}
              onPress={askLeave}
              style={{ borderColor: theme.danger }}
            />
          </View>
        </ScrollView>
      )}
    </Screen>
  );
}

const styles = StyleSheet.create({
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingHorizontal: space.lg,
    paddingVertical: space.md,
    gap: space.sm,
  },
  headerSide: { width: 26 },
  body: { paddingHorizontal: space.lg, paddingBottom: space.xl },
  nameRow: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
  nameInput: {
    flex: 1,
    borderWidth: 0.5,
    borderRadius: radius.md,
    paddingHorizontal: space.md,
    paddingVertical: 10,
  },
  saveBtn: {
    paddingHorizontal: space.md,
    paddingVertical: 10,
    borderRadius: radius.md,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  memberCountRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginVertical: space.md,
  },
  refreshBtn: { flexDirection: 'row', alignItems: 'center', gap: space.xs },
  exportRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    marginTop: space.lg,
    paddingVertical: space.md,
    borderTopWidth: StyleSheet.hairlineWidth,
    borderBottomWidth: StyleSheet.hairlineWidth,
  },
  exportText: { flex: 1, gap: 2 },
  memberRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    paddingVertical: space.md,
    borderBottomWidth: StyleSheet.hairlineWidth,
    borderBottomColor: 'transparent',
  },
  ownerTag: {
    paddingHorizontal: space.sm,
    paddingVertical: space.xxs,
    borderRadius: radius.pill,
    borderWidth: 0.5,
  },
  footer: { paddingTop: space.xl },
});
