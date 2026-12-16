/**
 * 「关于我」独立编辑页（/me/profile，深链 agf://me/profile）。
 *
 * 结构：
 * - 三组字段：我是谁（昵称 / 城市 / 职业 / 自我介绍）、我的日常（作息 / 偏好 / 重要的人 / 最近在忙）、边界（边界与忌讳）。
 * - 只提交变更字段（局部 patch），不做整份覆盖。
 * - 键盘不挡输入：KeyboardAvoidingView + ScrollView + 字段级 placeholder。
 * - 底部固定保存条：保存中 / 已保存 / 保存失败三态；有未保存改动时离开要先确认。
 */

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';

import { getProfile, putProfile } from '../../api/appApi';
import { AppBar, Screen } from '../../components/ui';
import { useApp } from '../../store/appStore';
import type { UserProfile } from '../../shared/contracts';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

type ProfileFieldKey = Exclude<keyof UserProfile, 'updated_at'>;

interface ProfileField {
  key: ProfileFieldKey;
  label: string;
  placeholder: string;
  multiline: boolean;
}

const PROFILE_GROUPS: Array<{ title: string; hint: string; fields: ProfileField[] }> = [
  {
    title: '我是谁',
    hint: '她会用这些认识你',
    fields: [
      { key: 'nickname', label: '昵称', placeholder: '她怎么叫你', multiline: false },
      { key: 'city', label: '城市', placeholder: '你在哪座城市', multiline: false },
      { key: 'occupation', label: '职业', placeholder: '你在做什么', multiline: false },
      { key: 'self_intro', label: '自我介绍', placeholder: '两三句就够，她记得住', multiline: true },
    ],
  },
  {
    title: '我的日常',
    hint: '让她知道什么时候该安静',
    fields: [
      { key: 'rhythm', label: '作息节奏', placeholder: '比如 早八晚十二，下午最忙', multiline: true },
      { key: 'preferences', label: '偏好', placeholder: '吃什么、听什么、喜欢什么', multiline: true },
      { key: 'important_people', label: '重要的人', placeholder: '想让她也认识的几个人', multiline: true },
      { key: 'recent', label: '最近在忙', placeholder: '手头正在忙的事', multiline: true },
    ],
  },
  {
    title: '边界',
    hint: '说清楚，她不会越线',
    fields: [
      { key: 'boundaries', label: '边界与忌讳', placeholder: '哪些话题先别碰', multiline: true },
    ],
  },
];

const ALL_FIELDS: ProfileField[] = PROFILE_GROUPS.flatMap((g) => g.fields);

function emptyDraft(): Record<ProfileFieldKey, string> {
  return {
    self_intro: '',
    nickname: '',
    city: '',
    occupation: '',
    rhythm: '',
    preferences: '',
    boundaries: '',
    important_people: '',
    recent: '',
  };
}

function draftFromProfile(profile: UserProfile | null): Record<ProfileFieldKey, string> {
  const draft = emptyDraft();
  if (!profile) return draft;
  for (const field of ALL_FIELDS) draft[field.key] = profile[field.key] ?? '';
  return draft;
}

export default function ProfileEditScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const boot = useApp((s) => s.boot);
  const refresh = useApp((s) => s.refresh);

  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [draft, setDraft] = useState<Record<ProfileFieldKey, string>>(emptyDraft());
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let alive = true;
    getProfile()
      .then((res) => {
        if (!alive) return;
        setProfile(res.profile);
        setDraft(draftFromProfile(res.profile));
      })
      .catch(() => {
        if (!alive) return;
        const fallback = boot?.profile ?? null;
        setProfile(fallback);
        setDraft(draftFromProfile(fallback));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const dirty = useMemo(() => {
    if (!profile) return false;
    return ALL_FIELDS.some((f) => draft[f.key] !== (profile[f.key] ?? ''));
  }, [draft, profile]);

  const save = useCallback(async () => {
    if (!dirty || saving) return;
    const patch: Partial<UserProfile> = {};
    for (const field of ALL_FIELDS) {
      if (draft[field.key] !== (profile?.[field.key] ?? '')) {
        patch[field.key] = draft[field.key];
      }
    }
    setSaving(true);
    setFailed(false);
    setMsg(null);
    try {
      const res = await putProfile(patch);
      setProfile(res.profile);
      setDraft(draftFromProfile(res.profile));
      setMsg('已保存，她知道你了');
      void refresh();
    } catch (err) {
      setFailed(true);
      setMsg(err instanceof Error ? err.message : '没保存上，再试一次');
    } finally {
      setSaving(false);
    }
  }, [dirty, saving, draft, profile, refresh]);

  const leave = useCallback(() => {
    if (!dirty) {
      onBack();
      return;
    }
    Alert.alert('有还没保存的改动', '现在离开，刚改的就丢了。', [
      { text: '继续编辑', style: 'cancel' },
      { text: '放弃改动', style: 'destructive', onPress: onBack },
    ]);
  }, [dirty, onBack]);

  const filled = ALL_FIELDS.filter((f) => draft[f.key].trim().length > 0).length;

  return (
    <Screen padded={false}>
      <AppBar title="关于我" onBack={leave} />
      <KeyboardAvoidingView
        behavior={Platform.OS === 'ios' ? 'padding' : undefined}
        style={{ flex: 1 }}
      >
        {loading ? (
          <View style={styles.center}>
            <ActivityIndicator color={theme.her} />
          </View>
        ) : (
          <ScrollView
            contentContainerStyle={styles.body}
            keyboardShouldPersistTaps="handled"
            showsVerticalScrollIndicator={false}
          >
            <Text style={[type.meta, { color: theme.text3, marginBottom: space.md }]}>
              {`已填 ${filled}/${ALL_FIELDS.length} 项 · 只提交改动过的部分`}
            </Text>

            {PROFILE_GROUPS.map((group) => (
              <View key={group.title} style={{ marginBottom: space.lg }}>
                <Text style={[styles.groupTitle, type.meta, { color: theme.text3 }]}>
                  {group.title}
                </Text>
                <Text style={[type.meta, { color: theme.text3, marginBottom: space.sm, opacity: 0.8 }]}>
                  {group.hint}
                </Text>
                <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
                  {group.fields.map((field, i) => (
                    <View key={field.key}>
                      {i > 0 ? <Divider /> : null}
                      <View style={styles.fieldRow}>
                        <Text style={[type.meta, { color: theme.text2, width: 86 }]}>{field.label}</Text>
                        <TextInput
                          value={draft[field.key]}
                          onChangeText={(text) => {
                            setMsg(null);
                            setFailed(false);
                            setDraft((prev) => ({ ...prev, [field.key]: text }));
                          }}
                          placeholder={field.placeholder}
                          placeholderTextColor={theme.text3}
                          multiline={field.multiline}
                          autoCapitalize="none"
                          style={[
                            styles.input,
                            { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line },
                            field.multiline ? styles.inputMulti : styles.inputSingle,
                          ]}
                        />
                      </View>
                    </View>
                  ))}
                </View>
              </View>
            ))}
          </ScrollView>
        )}

        <View style={[styles.saveBar, { backgroundColor: theme.surface, borderTopColor: theme.line }]}>
          <Text
            style={[
              type.meta,
              {
                flex: 1,
                color: failed ? theme.danger : dirty ? theme.warning : theme.text3,
              },
            ]}
            numberOfLines={2}
          >
            {dirty ? (msg && failed ? msg : '有未保存的改动') : msg ?? '这些只用来让她更懂你'}
          </Text>
          <Pressable
            onPress={() => void save()}
            disabled={!dirty || saving}
            accessibilityRole="button"
            accessibilityLabel="保存关于我"
            style={[
              styles.saveBtn,
              {
                backgroundColor: theme.accentSoft,
                borderWidth: 1,
                borderColor: theme.accent,
                opacity: dirty && !saving ? 1 : 0.4,
              },
            ]}
          >
            {saving ? (
              <ActivityIndicator size="small" color={theme.accent} />
            ) : (
              <Text style={[styles.saveText, { color: theme.text }]}>保存</Text>
            )}
          </Pressable>
        </View>
      </KeyboardAvoidingView>
    </Screen>
  );
}

function Divider() {
  const { theme } = useTheme();
  return <View style={[styles.divider, { backgroundColor: theme.line }]} />;
}

const styles = StyleSheet.create({
  center: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  body: { paddingHorizontal: space.lg, paddingTop: space.md, paddingBottom: 40 },
  groupTitle: { letterSpacing: 0.4, marginBottom: 2 },
  card: { borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, overflow: 'hidden' },
  fieldRow: { paddingHorizontal: space.lg, paddingVertical: 12, gap: 8 },
  input: {
    borderRadius: radius.input ?? 8,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 15,
  },
  inputSingle: { height: 42, textAlignVertical: 'center' },
  inputMulti: { minHeight: 72, textAlignVertical: 'top' },
  divider: { height: StyleSheet.hairlineWidth, marginLeft: space.lg },
  saveBar: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    paddingHorizontal: space.lg,
    paddingTop: 12,
    paddingBottom: 18,
    borderTopWidth: StyleSheet.hairlineWidth,
  },
  saveBtn: {
    minWidth: 96,
    height: 44,
    borderRadius: radius.sm,
    alignItems: 'center',
    justifyContent: 'center',
  },
  saveText: { color: '#2D2B27', fontSize: 15, fontWeight: '600' },
});