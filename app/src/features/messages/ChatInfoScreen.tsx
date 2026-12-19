/**
 * 聊天信息页（1.8.0 · 微信式信息架构，纸感浅色皮肤）。
 *
 * 入口：聊天页右上角唯一的「⋯」（`ChatHeader`）。单聊 / 群聊共用这一页，
 * 群聊额外多出群名编辑、成员网格、退群。
 *
 * 页内顺序按微信「聊天信息」：
 *   1) 角色卡 / 群卡（点击进资料或群设置，单聊带语音 · 视频通话）
 *   2) 查找聊天记录
 *   3) 消息免打扰 · 置顶聊天 · 提醒（都写本地偏好 + 上行 /sync/threads，跨端同步）
 *   4) 设置当前聊天背景（浅色纸感预设，写偏好 + 上行）
 *   5) 清空聊天记录 / 导出聊天记录
 *   6) 投诉（跳反馈页并预填「投诉」）
 *   7) 群聊：退出群聊
 *
 * 这里没有假开关：三个开关都立刻落库并上行；打开/关闭的效果在真实链路上：
 * - 置顶 / 免打扰：会话列表排序与「静音」标记（`lib/threadPrefs`）；
 * - 提醒：前台通知处理器读同一份偏好，关掉即不弹该线程提醒（`lib/notifications`）；
 * - 背景：聊天页底衬叠一层对应纸色膜（`lib/chatBackground`）。
 */

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Alert,
  Pressable,
  ScrollView,
  StyleSheet,
  Switch,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { canLeaveGroup, getGroup, leaveGroup, renameGroup, type GroupMemberInfo } from '../../api/groupApi';
import { Card, Divider, PrimaryButton, Screen, Skeleton } from '../../components/ui';
import { CHAT_BACKGROUNDS, resolveChatBackground } from '../../lib/chatBackground';
import { deleteThreadPrefs, queueThreadSync } from '../../lib/syncPrefs';
import { directThreadId, groupThreadId } from '../../lib/threadSessions';
import { clearPref, DEFAULT_PREF, loadPrefs, setPref, type ThreadPref } from '../../lib/threadPrefs';
import { useApp } from '../../store/appStore';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

import { PortraitAvatar } from './PortraitAvatar';
import { requestThreadIntent } from './chatInfoBus';
import { clearThreadMessagesOnly, exportGroupAndShare, exportThreadAndShare } from './chatThreadActions';

export interface ChatInfoScreenProps {
  kind: 'direct' | 'multi';
  /** 单聊为角色 id，群聊为房间 id */
  targetId: string;
  title?: string;
  onBack: () => void;
  /** 单聊：打开角色资料 / 设置 */
  onOpenProfile?: (cid: string) => void;
  onOpenCall?: () => void;
  onOpenVideoCall?: () => void;
  /** 她的记忆 / 知识库 / 剧情线（页内跳转，全部用已有页面） */
  onOpenMemory?: () => void;
  onOpenKnowledge?: () => void;
  onOpenStoryline?: () => void;
  /** 投诉：跳反馈页并预填 */
  onComplain?: () => void;
  /** 退群成功后的收尾（回到消息列表） */
  onLeftGroup?: () => void;
}

export default function ChatInfoScreen({
  kind,
  targetId,
  title,
  onBack,
  onOpenProfile,
  onOpenCall,
  onOpenVideoCall,
  onOpenMemory,
  onOpenKnowledge,
  onOpenStoryline,
  onComplain,
  onLeftGroup,
}: ChatInfoScreenProps) {
  const { theme, type } = useTheme();
  const boot = useApp((s) => s.boot);
  const threadId = kind === 'direct' ? directThreadId(targetId) : groupThreadId(targetId);

  const [prefs, setPrefs] = useState<ThreadPref>(DEFAULT_PREF);
  const [savingPref, setSavingPref] = useState(false);
  const [bgOpen, setBgOpen] = useState(false);
  const [busy, setBusy] = useState(false);

  // 群聊数据
  const [members, setMembers] = useState<GroupMemberInfo[]>([]);
  const [owner, setOwner] = useState('');
  const [groupName, setGroupName] = useState(title ?? '');
  const [nameDraft, setNameDraft] = useState(title ?? '');
  const [renaming, setRenaming] = useState(false);
  const [loadingGroup, setLoadingGroup] = useState(kind === 'multi');
  const [groupError, setGroupError] = useState<string | null>(null);

  const character = useMemo(
    () => boot?.characters.find((c) => c.id === targetId),
    [boot?.characters, targetId],
  );

  // 偏好：进页读一次（含跨端合并后的本地值）
  useEffect(() => {
    let alive = true;
    void loadPrefs().then((map) => {
      if (alive) setPrefs(map[threadId] ?? DEFAULT_PREF);
    });
    return () => {
      alive = false;
    };
  }, [threadId]);

  // 群资料
  useEffect(() => {
    if (kind !== 'multi') return;
    let alive = true;
    setLoadingGroup(true);
    setGroupError(null);
    getGroup(targetId)
      .then((group) => {
        if (!alive) return;
        setMembers(group.members ?? []);
        setOwner(group.owner ?? '');
        setGroupName(group.name || title || '');
        setNameDraft(group.name || title || '');
      })
      .catch(() => {
        if (!alive) return;
        const room = boot?.groups.find((g) => g.room_id === targetId);
        setMembers(
          (room?.member_ids ?? []).map((cid) => ({
            character_id: cid,
            name: boot?.characters.find((c) => c.id === cid)?.name ?? cid,
          })),
        );
        setGroupName(room?.name ?? title ?? '');
        setNameDraft(room?.name ?? title ?? '');
        setGroupError('群资料没连上，成员以本机列表为准');
      })
      .finally(() => {
        if (alive) setLoadingGroup(false);
      });
    return () => {
      alive = false;
    };
  }, [boot?.characters, boot?.groups, kind, targetId, title]);

  /** 开关：先落本地（立刻回显），再 debounce 上行服务端 */
  const patchPref = useCallback(
    async (patch: Partial<ThreadPref>) => {
      setPrefs((prev) => ({ ...prev, ...patch }));
      setSavingPref(true);
      try {
        await setPref(threadId, patch);
        // updated_at 由 queueThreadSync → pushThreadPref 统一打点，这里只传字段
        queueThreadSync(threadId, {
          ...(patch.pinned === undefined ? {} : { pinned: patch.pinned }),
          ...(patch.muted === undefined ? {} : { muted: patch.muted }),
          ...(patch.alert === undefined ? {} : { alert: patch.alert }),
          ...(patch.background === undefined ? {} : { background: patch.background }),
        });
      } catch {
        setPrefs((prev) => ({ ...prev, ...patch }));
      } finally {
        setSavingPref(false);
      }
    },
    [threadId],
  );

  const openSearch = () => {
    requestThreadIntent(threadId, 'search');
    onBack();
  };

  const doExport = async () => {
    setBusy(true);
    try {
      if (kind === 'direct') {
        await exportThreadAndShare(targetId, 'md');
      } else {
        await exportGroupAndShare(targetId, 'md');
      }
    } catch (err) {
      Alert.alert('导出没成功', err instanceof Error ? err.message : '再试一次');
    } finally {
      setBusy(false);
    }
  };

  const askClear = () => {
    Alert.alert(
      '清空聊天记录',
      '只清空这段聊天里的消息记录，不会清除她记住的事实与情景记忆。确定清空吗？',
      [
        { text: '取消', style: 'cancel' },
        {
          text: '清空记录',
          style: 'destructive',
          onPress: () => {
            void (async () => {
              setBusy(true);
              try {
                await clearThreadMessagesOnly(targetId);
                // 非阻塞：清掉该会话的同步偏好与本地镜像，回到默认置顶/免打扰；
                // 服务端删除失败不阻塞，留待下次启动同步补偿。
                void deleteThreadPrefs(threadId).catch(() => undefined);
                await clearPref(threadId).catch(() => undefined);
                setPrefs(DEFAULT_PREF);
                requestThreadIntent(threadId, 'reload');
                onBack();
              } catch (err) {
                Alert.alert('清空没成功', err instanceof Error ? err.message : '再试一次');
              } finally {
                setBusy(false);
              }
            })();
          },
        },
      ],
    );
  };

  const saveName = async () => {
    const next = nameDraft.trim();
    if (!next || renaming) return;
    setRenaming(true);
    try {
      const group = await renameGroup(targetId, next);
      setGroupName(group.name || next);
      setNameDraft(group.name || next);
      setMembers(group.members ?? members);
    } catch (err) {
      setGroupError(err instanceof Error ? err.message : '改名没保存上，再试一次');
    } finally {
      setRenaming(false);
    }
  };

  const askLeave = () => {
    Alert.alert('退出群聊', '退群后不再收到这个群的消息，确定退出？', [
      { text: '取消', style: 'cancel' },
      {
        text: '退出',
        style: 'destructive',
        onPress: () => {
          if (!canLeaveGroup({ confirmed: true, leaving: false })) return;
          void (async () => {
            setBusy(true);
            try {
              await leaveGroup(targetId);
              onLeftGroup ? onLeftGroup() : onBack();
            } catch (err) {
              Alert.alert('退群没成功', err instanceof Error ? err.message : '再试一次');
              setBusy(false);
            }
          })();
        },
      },
    ]);
  };

  const bg = resolveChatBackground(prefs.background);

  return (
    <Screen padded={false} paperCalm>
      <View style={styles.header}>
        <Pressable onPress={onBack} hitSlop={12} accessibilityRole="button" accessibilityLabel="返回">
          <Ionicons name="chevron-back" size={26} color={theme.text} />
        </Pressable>
        <Text style={[type.nav, { color: theme.text, flex: 1, textAlign: 'center', fontSize: 17 }]}>
          聊天信息
        </Text>
        <View style={styles.headerSide} />
      </View>

      <ScrollView contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled">
        {/* 1) 角色卡 / 群卡 */}
        {kind === 'direct' ? (
          <Card style={styles.card}>
            <Pressable
              onPress={() => onOpenProfile?.(targetId)}
              accessibilityRole="button"
              accessibilityLabel="打开角色资料"
              style={styles.profileRow}
            >
              <PortraitAvatar cid={targetId} name={character?.name || title || ''} size={52} />
              <View style={{ flex: 1, minWidth: 0 }}>
                <Text style={[type.title, { color: theme.text }]} numberOfLines={1}>
                  {character?.name || title || '她'}
                </Text>
                <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]} numberOfLines={1}>
                  {character?.tagline || '点开看她的资料与设置'}
                </Text>
              </View>
              <Ionicons name="chevron-forward" size={18} color={theme.text3} />
            </Pressable>
            <Divider />
            <View style={styles.callRow}>
              <Pressable
                onPress={onOpenCall}
                accessibilityRole="button"
                accessibilityLabel="语音通话"
                style={({ pressed }) => [
                  styles.callBtn,
                  { borderColor: theme.line, backgroundColor: theme.surface2, opacity: pressed ? 0.75 : 1 },
                ]}
              >
                <Ionicons name="call-outline" size={18} color={theme.text} />
                <Text style={[type.meta, { color: theme.text, fontWeight: '600' }]}>语音通话</Text>
              </Pressable>
              <Pressable
                onPress={onOpenVideoCall}
                accessibilityRole="button"
                accessibilityLabel="视频通话"
                style={({ pressed }) => [
                  styles.callBtn,
                  { borderColor: theme.line, backgroundColor: theme.surface2, opacity: pressed ? 0.75 : 1 },
                ]}
              >
                <Ionicons name="videocam-outline" size={18} color={theme.text} />
                <Text style={[type.meta, { color: theme.text, fontWeight: '600' }]}>视频通话</Text>
              </Pressable>
            </View>
          </Card>
        ) : (
          <Card style={styles.card}>
            {loadingGroup ? (
              <View style={{ gap: space.sm }}>
                <Skeleton height={18} width="45%" />
                <Skeleton height={44} width="100%" />
              </View>
            ) : (
              <>
                <View style={styles.groupNameRow}>
                  <TextInput
                    value={nameDraft}
                    onChangeText={setNameDraft}
                    placeholder="群名称"
                    placeholderTextColor={theme.text3}
                    maxLength={40}
                    style={[
                      styles.nameInput,
                      type.body,
                      { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.hair },
                    ]}
                    accessibilityLabel="群名称"
                  />
                  <Pressable
                    onPress={() => void saveName()}
                    disabled={renaming || !nameDraft.trim() || nameDraft.trim() === groupName}
                    accessibilityRole="button"
                    accessibilityLabel="保存群名"
                    style={[
                      styles.saveBtn,
                      {
                        borderColor: theme.accent,
                        opacity: renaming || !nameDraft.trim() || nameDraft.trim() === groupName ? 0.4 : 1,
                      },
                    ]}
                  >
                    <Text style={[type.meta, { color: theme.accent, fontWeight: '600' }]}>
                      {renaming ? '保存中…' : '保存'}
                    </Text>
                  </Pressable>
                </View>
                <Text style={[type.meta, { color: theme.text3, marginTop: space.sm }]}>
                  {members.length} 位成员
                </Text>
                <View style={styles.memberGrid}>
                  {members.map((member) => (
                    <Pressable
                      key={member.character_id}
                      onPress={() => onOpenProfile?.(member.character_id)}
                      accessibilityRole="button"
                      accessibilityLabel={`打开${member.name}的资料`}
                      style={styles.memberCell}
                    >
                      <PortraitAvatar cid={member.character_id} name={member.name} size={44} />
                      <Text style={[type.meta, { color: theme.text2, maxWidth: 64 }]} numberOfLines={1}>
                        {member.name}
                      </Text>
                      {owner && member.character_id === owner ? (
                        <Text style={[type.meta, { color: theme.her, fontSize: 10 }]}>群主</Text>
                      ) : null}
                    </Pressable>
                  ))}
                </View>
                {groupError ? (
                  <Text style={[type.meta, { color: theme.danger, marginTop: space.sm }]}>{groupError}</Text>
                ) : null}
              </>
            )}
          </Card>
        )}

        {/* 2) 聊天记录 */}
        <SectionTitle text="聊天记录" />
        <Card style={styles.card}>
          <Row
            icon="search-outline"
            label="查找聊天记录"
            subtitle="回到聊天页打开线程内搜索，点结果直接定位"
            onPress={openSearch}
            right={<Ionicons name="chevron-forward" size={18} color={theme.text3} />}
          />
          <Divider />
          <Row
            icon="download-outline"
            label="导出聊天记录"
            subtitle="导出成 Markdown 再分享"
            disabled={busy}
            onPress={() => void doExport()}
            right={<Ionicons name="chevron-forward" size={18} color={theme.text3} />}
          />
          <Divider />
          <Row
            icon="trash-outline"
            label="清空聊天记录"
            subtitle="只清这段消息，不动她记住的事实与情景"
            danger
            disabled={busy}
            onPress={askClear}
            right={<Ionicons name="chevron-forward" size={18} color={theme.text3} />}
          />
        </Card>

        {/* 3) 消息设置 */}
        <SectionTitle text="消息设置" />
        <Card style={styles.card}>
          <ToggleRow
            label="消息免打扰"
            hint="这个会话来消息时不响"
            value={prefs.muted}
            disabled={savingPref}
            onChange={(v) => void patchPref({ muted: v })}
          />
          <Divider />
          <ToggleRow
            label="置顶聊天"
            hint="排在消息列表最上面"
            value={prefs.pinned}
            disabled={savingPref}
            onChange={(v) => void patchPref({ pinned: v })}
          />
          <Divider />
          <ToggleRow
            label="提醒"
            hint="关掉后只留未读角标，不弹提醒"
            value={prefs.alert}
            disabled={savingPref}
            onChange={(v) => void patchPref({ alert: v })}
          />
        </Card>

        {/* 4) 聊天背景 */}
        <SectionTitle text="聊天背景" />
        <Card style={styles.card}>
          <Row
            icon="color-palette-outline"
            label="设置当前聊天背景"
            subtitle={`当前：${bg.name}`}
            onPress={() => setBgOpen((v) => !v)}
            right={
              <Ionicons name={bgOpen ? 'chevron-up' : 'chevron-down'} size={18} color={theme.text3} />
            }
          />
          {bgOpen ? (
            <View style={styles.bgRow}>
              {CHAT_BACKGROUNDS.map((preset) => {
                const active = preset.id === bg.id;
                return (
                  <Pressable
                    key={preset.id || 'default'}
                    onPress={() => {
                      void patchPref({ background: preset.id });
                      setBgOpen(false);
                    }}
                    accessibilityRole="button"
                    accessibilityLabel={`背景 ${preset.name}`}
                    style={[
                      styles.bgChip,
                      {
                        borderColor: active ? theme.accent : theme.line,
                        backgroundColor:
                          preset.wash === 'transparent' ? theme.surface2 : preset.wash,
                      },
                    ]}
                  >
                    <Text style={[type.meta, { color: theme.text, fontWeight: active ? '700' : '400' }]}>
                      {preset.name}
                    </Text>
                    <Text style={[type.meta, { color: theme.text3, fontSize: 10 }]} numberOfLines={1}>
                      {preset.hint}
                    </Text>
                  </Pressable>
                );
              })}
            </View>
          ) : null}
        </Card>

        {/* 5) 角色功能（只放真实可达的入口） */}
        {kind === 'direct' &&
        (onOpenProfile || onOpenMemory || onOpenKnowledge || onOpenStoryline) ? (
          <>
            <SectionTitle text="她的设定与内容" />
            <Card style={styles.card}>
              {onOpenProfile ? (
                <>
                  <Row
                    icon="person-outline"
                    label="角色资料与设置"
                    subtitle="人设、语气、声音、数据都在这里"
                    onPress={() => onOpenProfile(targetId)}
                    right={<Ionicons name="chevron-forward" size={18} color={theme.text3} />}
                  />
                  <Divider />
                </>
              ) : null}
              {onOpenMemory ? (
                <>
                  <Row
                    icon="albums-outline"
                    label="她的记忆"
                    subtitle="看看她记住了什么"
                    onPress={onOpenMemory}
                    right={<Ionicons name="chevron-forward" size={18} color={theme.text3} />}
                  />
                  <Divider />
                </>
              ) : null}
              {onOpenKnowledge ? (
                <>
                  <Row
                    icon="library-outline"
                    label="她的知识库"
                    subtitle="资料与检索来源"
                    onPress={onOpenKnowledge}
                    right={<Ionicons name="chevron-forward" size={18} color={theme.text3} />}
                  />
                  <Divider />
                </>
              ) : null}
              {onOpenStoryline ? (
                <Row
                  icon="git-branch-outline"
                  label="她的剧情线"
                  subtitle="章节、节点与走向"
                  onPress={onOpenStoryline}
                  right={<Ionicons name="chevron-forward" size={18} color={theme.text3} />}
                />
              ) : null}
            </Card>
          </>
        ) : null}

        {/* 6) 反馈 */}
        <SectionTitle text="反馈" />
        <Card style={styles.card}>
          <Row
            icon="flag-outline"
            label="投诉"
            subtitle="这段对话有问题？直接反馈给我们"
            onPress={() => onComplain?.()}
            right={<Ionicons name="chevron-forward" size={18} color={theme.text3} />}
          />
        </Card>

        {/* 7) 退群 */}
        {kind === 'multi' ? (
          <View style={styles.footer}>
            <PrimaryButton
              label={busy ? '处理中…' : '退出群聊'}
              disabled={busy || loadingGroup}
              onPress={askLeave}
              style={{ borderColor: theme.danger }}
            />
          </View>
        ) : null}
      </ScrollView>
    </Screen>
  );
}

function SectionTitle({ text }: { text: string }) {
  const { theme, type } = useTheme();
  return (
    <Text
      style={[type.meta, { color: theme.text3, marginTop: space.sm, marginLeft: space.xs }]}
      accessibilityRole="header"
    >
      {text}
    </Text>
  );
}

function Row({
  icon,
  label,
  subtitle,
  right,
  onPress,
  danger,
  disabled,
}: {
  icon: keyof typeof Ionicons.glyphMap;
  label: string;
  subtitle?: string;
  right?: React.ReactNode;
  onPress?: () => void;
  danger?: boolean;
  disabled?: boolean;
}) {
  const { theme, type } = useTheme();
  return (
    <Pressable
      onPress={onPress}
      disabled={disabled}
      accessibilityRole="button"
      accessibilityLabel={label}
      style={({ pressed }) => [
        styles.row,
        { opacity: disabled ? 0.5 : pressed ? 0.75 : 1 },
      ]}
    >
      <Ionicons name={icon} size={20} color={danger ? theme.danger : theme.text2} />
      <View style={{ flex: 1, minWidth: 0 }}>
        <Text style={[type.body, { color: danger ? theme.danger : theme.text }]}>{label}</Text>
        {subtitle ? (
          <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]} numberOfLines={1}>
            {subtitle}
          </Text>
        ) : null}
      </View>
      {right}
    </Pressable>
  );
}

function ToggleRow({
  label,
  hint,
  value,
  onChange,
  disabled,
}: {
  label: string;
  hint: string;
  value: boolean;
  onChange: (v: boolean) => void;
  disabled?: boolean;
}) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.row}>
      <View style={{ flex: 1, minWidth: 0 }}>
        <Text style={[type.body, { color: theme.text }]}>{label}</Text>
        <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]} numberOfLines={1}>
          {hint}
        </Text>
      </View>
      <Switch
        value={value}
        onValueChange={onChange}
        disabled={disabled}
        accessibilityLabel={`${label}开关`}
      />
    </View>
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
  body: { paddingHorizontal: space.lg, paddingBottom: space.xl, gap: space.md },
  card: { padding: 0, overflow: 'hidden' },
  profileRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    padding: space.lg,
  },
  callRow: { flexDirection: 'row', gap: space.sm, padding: space.md },
  callBtn: {
    flex: 1,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: space.xs,
    paddingVertical: 10,
    borderRadius: radius.md,
    borderWidth: StyleSheet.hairlineWidth,
  },
  groupNameRow: { flexDirection: 'row', alignItems: 'center', gap: space.sm, padding: space.md },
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
  memberGrid: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: space.md,
    paddingHorizontal: space.md,
    paddingBottom: space.md,
  },
  memberCell: { width: 64, alignItems: 'center', gap: 4 },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    paddingHorizontal: space.lg,
    paddingVertical: 14,
  },
  bgRow: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: space.sm,
    paddingHorizontal: space.lg,
    paddingBottom: space.md,
  },
  bgChip: {
    paddingHorizontal: space.md,
    paddingVertical: space.sm,
    borderRadius: radius.md,
    borderWidth: 1,
    alignItems: 'center',
    gap: 2,
  },
  footer: { paddingTop: space.sm },
});