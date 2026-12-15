/**
 * 拉她们一起：从可见角色里选 2–6 人，POST /groups。
 * 成员必须来自 bootstrap 角色集合；数量校验与后端口径一致（02 §8）。
 */

import React, { useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';

import { createGroup } from '../../api/appApi';
import { Avatar, EmptyState, ErrorState, PrimaryButton, Screen, Skeleton } from '../../components/ui';
import { useApp } from '../../store/appStore';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

const MIN_MEMBERS = 2;
const MAX_MEMBERS = 6;

export default function CreateGroup({
  onBack,
  onCreated,
}: {
  onBack: () => void;
  onCreated: (roomId: string, name: string) => void;
}) {
  const { theme, type } = useTheme();
  const boot = useApp((s) => s.boot);
  const lastError = useApp((s) => s.lastError);
  const refresh = useApp((s) => s.refresh);
  const characters = boot?.characters ?? [];

  const [selected, setSelected] = useState<string[]>([]);
  const [name, setName] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const toggle = (cid: string) => {
    setError(null);
    setSelected((prev) => {
      if (prev.includes(cid)) return prev.filter((id) => id !== cid);
      if (prev.length >= MAX_MEMBERS) return prev;
      return [...prev, cid];
    });
  };

  const submit = async () => {
    if (submitting) return;
    if (selected.length < MIN_MEMBERS) {
      setError(`至少选 ${MIN_MEMBERS} 位角色`);
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const room = await createGroup(name.trim() || '她们', selected);
      // 先刷新 bootstrap，再进群聊：否则 GroupChatRoute 在旧 boot.groups 里查不到新房，
      // 标题会显示「未命名 / 0 人」。
      await refresh();
      onCreated(room.room_id, room.name);
    } catch (err) {
      setError(err instanceof Error ? err.message : '没拉成，再试一次');
    } finally {
      setSubmitting(false);
    }
  };

  if (!boot) {
    return (
      <Screen>
        <Skeleton height={20} width="50%" />
        <Skeleton height={56} width="100%" />
        <Skeleton height={56} width="100%" />
        <Skeleton height={56} width="100%" />
      </Screen>
    );
  }

  if (lastError && characters.length === 0) {
    return (
      <Screen>
        <ErrorState message={lastError} onRetry={() => void refresh()} />
      </Screen>
    );
  }

  if (characters.length === 0) {
    return (
      <Screen>
        <EmptyState title="暂时没有可以一起聊的角色" hint="先在角色页把她带在身边" />
      </Screen>
    );
  }

  return (
    <Screen padded={false}>
      <View style={styles.header}>
        <Pressable onPress={onBack} hitSlop={12} style={styles.back}>
          <Text style={[type.body, { color: theme.text }]}>‹</Text>
        </Pressable>
        <Text style={[type.title, { color: theme.text, flex: 1 }]}>拉她们一起</Text>
      </View>

      <ScrollView contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled">
        <Text style={[type.meta, { color: theme.textDim, marginBottom: space.xs }]}>给她们起个名字（可选）</Text>
        <TextInput
          value={name}
          onChangeText={setName}
          placeholder="她们"
          placeholderTextColor={theme.textDim}
          maxLength={40}
          style={[
            styles.input,
            type.body,
            { color: theme.text, backgroundColor: theme.surfaceAlt, borderColor: theme.hair },
          ]}
        />

        <Text style={[type.meta, { color: theme.textDim, marginVertical: space.md }]}>
          选择成员（{selected.length}/{MAX_MEMBERS}）
        </Text>

        {characters.map((c) => {
          const checked = selected.includes(c.id);
          return (
            <Pressable
              key={c.id}
              onPress={() => toggle(c.id)}
              style={[
                styles.item,
                {
                  borderColor: checked ? theme.brand : theme.hair,
                  backgroundColor: checked ? theme.surfaceAlt : theme.surface,
                },
              ]}
            >
              <Avatar id={c.id} name={c.name} uri={c.avatar_url} size={40} />
              <View style={{ flex: 1 }}>
                <Text style={[type.body, { color: theme.text }]}>{c.name}</Text>
                {c.tagline ? (
                  <Text style={[type.meta, { color: theme.textDim }]} numberOfLines={1}>
                    {c.tagline}
                  </Text>
                ) : null}
              </View>
              <View
                style={[
                  styles.check,
                  {
                    borderColor: checked ? theme.brand : theme.hair,
                    backgroundColor: checked ? theme.brand : 'transparent',
                  },
                ]}
              >
                {checked ? <Text style={{ color: '#FFFFFF', fontSize: 12 }}>✓</Text> : null}
              </View>
            </Pressable>
          );
        })}

        {error ? (
          <Text style={[type.meta, { color: theme.danger, marginTop: space.md }]}>{error}</Text>
        ) : null}
      </ScrollView>

      <View style={styles.footer}>
        <PrimaryButton
          label={submitting ? '邀请中…' : `拉 ${selected.length} 人`}
          disabled={submitting || selected.length < MIN_MEMBERS}
          onPress={() => void submit()}
        />
      </View>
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
  back: { paddingRight: space.sm },
  body: { paddingHorizontal: space.lg, paddingBottom: space.xl },
  input: { borderWidth: 0.5, borderRadius: radius.md, paddingHorizontal: space.md, paddingVertical: 10 },
  item: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    padding: space.md,
    borderRadius: radius.md,
    borderWidth: 0.5,
    marginBottom: space.sm,
  },
  check: {
    width: 22,
    height: 22,
    borderRadius: radius.pill,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  footer: { paddingHorizontal: space.lg, paddingVertical: space.md, borderTopWidth: 0.5, borderTopColor: 'transparent' },
});
