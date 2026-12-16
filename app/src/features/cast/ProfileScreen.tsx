/**
 * 角色资料页（真实实现，替换原 TODO 兜底）。
 *
 * 分区：
 * - 基础：名字 / 关系 / 一句话标签。
 * - 语气：读写 `getCharacterStyle` / `putCharacterStyle`（句长、气泡数、标点率、表情率、语气词、称谓、回复间隔）。
 * - 数据：清空这段记忆（`resetThread`）。
 * - 进入聊天：跳到单聊。
 */

import React, { useEffect, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import * as ImagePicker from 'expo-image-picker';

import {
  deleteCharacter,
  getCharacter,
  getCharacterStyle,
  putCharacterStyle,
  resetThread,
} from '../../api/appApi';
import { AppBar, PrimaryButton, Screen } from '../../components/ui';
import { InfoCardPortrait } from '../../components/InfoCard';
import { usePortrait, usePortraitEditing } from '../../lib/portrait';
import type { CharacterSummary, StyleProfile } from '../../shared/contracts';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

interface Props {
  cid: string;
  onBack: () => void;
  onOpenChat: (cid: string) => void;
}

function splitList(text: string): string[] {
  return text
    .split(/[\n、，,]/)
    .map((s) => s.trim())
    .filter(Boolean);
}

function num(v: string, fallback: number): number {
  const n = Number(v);
  return Number.isFinite(n) ? n : fallback;
}

export default function ProfileScreen({ cid, onBack, onOpenChat }: Props) {
  const { theme, type } = useTheme();
  const portrait = usePortraitEditing(cid);

  const [summary, setSummary] = useState<CharacterSummary | null>(null);
  const [style, setStyle] = useState<StyleProfile | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [toast, setToast] = useState<string | null>(null);

  const [form, setForm] = useState({
    maxChars: '',
    maxBubbles: '',
    multiMaxChars: '',
    multiMaxBubbles: '',
    punctuationRate: '',
    emojiRate: '',
    replyDelay: '',
    particles: '',
    addressTerms: '',
  });

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError(null);
    Promise.all([getCharacter(cid), getCharacterStyle(cid)])
      .then(([charRes, styleRes]) => {
        if (!alive) return;
        setSummary(charRes);
        setStyle(styleRes.style);
        setForm({
          maxChars: String(styleRes.style.max_chars ?? ''),
          maxBubbles: String(styleRes.style.max_bubbles ?? ''),
          multiMaxChars: String(styleRes.style.multi_max_chars ?? ''),
          multiMaxBubbles: String(styleRes.style.multi_max_bubbles ?? ''),
          punctuationRate: String(styleRes.style.punctuation_rate ?? ''),
          emojiRate: String(styleRes.style.emoji_rate ?? ''),
          replyDelay: String(styleRes.style.reply_delay ?? ''),
          particles: (styleRes.style.particles ?? []).join('、'),
          addressTerms: (styleRes.style.address_terms ?? []).join('、'),
        });
      })
      .catch((err) => {
        if (alive) setError(err instanceof Error ? err.message : '角色资料暂时读不到');
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [cid]);

  const showToast = (message: string) => {
    setToast(message);
    setTimeout(() => setToast(null), 1800);
  };

  const saveStyle = async () => {
    if (!style || saving) return;
    const patch: Partial<StyleProfile> = {
      max_chars: Math.round(num(form.maxChars, style.max_chars)),
      max_bubbles: Math.round(num(form.maxBubbles, style.max_bubbles)),
      multi_max_chars: Math.round(num(form.multiMaxChars, style.multi_max_chars)),
      multi_max_bubbles: Math.round(num(form.multiMaxBubbles, style.multi_max_bubbles)),
      punctuation_rate: Math.max(0, Math.min(1, num(form.punctuationRate, style.punctuation_rate))),
      emoji_rate: Math.max(0, Math.min(1, num(form.emojiRate, style.emoji_rate))),
      reply_delay: Math.round(num(form.replyDelay, style.reply_delay)),
      particles: splitList(form.particles),
      address_terms: splitList(form.addressTerms),
    };
    setSaving(true);
    try {
      const res = await putCharacterStyle(cid, patch);
      setStyle(res.style);
      showToast('语气已保存');
    } catch (err) {
      Alert.alert('没保存', err instanceof Error ? err.message : '再试一次。');
    } finally {
      setSaving(false);
    }
  };

  const onPickPortrait = async () => {
    try {
      const res = await ImagePicker.launchImageLibraryAsync({
        mediaTypes: ['images'],
        allowsEditing: true,
        aspect: [3, 4],
        quality: 0.9,
      });
      if (res.canceled || !res.assets?.length) return;
      await portrait.apply(res.assets[0].uri);
      showToast('她的样子换好了');
    } catch (err) {
      Alert.alert('没换成', err instanceof Error ? err.message : '换一张试试。');
    }
  };

  const onResetPortrait = () => {
    Alert.alert('换回默认的样子', '现在这张只存在这台手机上，换回后就没法找回。确定？', [
      { text: '再想想', style: 'cancel' },
      {
        text: '换回默认',
        style: 'destructive',
        onPress: async () => {
          try {
            await portrait.reset();
            showToast('已经换回默认的样子');
          } catch (err) {
            Alert.alert('没换回来', err instanceof Error ? err.message : '再试一次。');
          }
        },
      },
    ]);
  };

  const onResetThread = () => {
    Alert.alert('清空这段记忆', '清空后她会重新认识你，聊天记录还在。确定？', [
      { text: '取消', style: 'cancel' },
      {
        text: '清空',
        style: 'destructive',
        onPress: async () => {
          try {
            await resetThread(cid);
            showToast('她重新认识你了，聊天记录还在');
          } catch (err) {
            Alert.alert('没清掉', err instanceof Error ? err.message : '再试一次。');
          }
        },
      },
    ]);
  };

  const name = summary?.name ?? '';
  const relationship = summary?.relationship ?? '';
  const tagline = summary?.tagline ?? '';
  const heroPortrait = usePortrait(cid, 'cast-hero', { name, relationship, status: tagline });
  const deletable = summary?.builtin === false;

  const onDeleteCharacter = () => {
    Alert.alert('删除她', `「${name || '她'}」和这段关系会被清掉，聊天记录也会一起消失。确定？`, [
      { text: '再想想', style: 'cancel' },
      {
        text: '删除',
        style: 'destructive',
        onPress: async () => {
          try {
            setSaving(true);
            await deleteCharacter(cid);
            showToast('已经删掉了');
            setTimeout(onBack, 600);
          } catch (err) {
            Alert.alert('没删掉', err instanceof Error ? err.message : '再试一次。');
          } finally {
            setSaving(false);
          }
        },
      },
    ]);
  };

  return (
    <Screen padded={false}>
      <AppBar title={name || '角色'} onBack={onBack} />

      {loading ? (
        <View style={styles.center}>
          <ActivityIndicator size="large" color="#B4703F" />
        </View>
      ) : error ? (
        <View style={styles.center}>
          <Text style={[type.body, { color: theme.text2 }]}>{error}</Text>
          <Pressable onPress={() => {
            setLoading(true);
            setError(null);
            Promise.all([getCharacter(cid), getCharacterStyle(cid)])
              .then(([charRes, styleRes]) => {
                setSummary(charRes);
                setStyle(styleRes.style);
              })
              .catch((err) => setError(err instanceof Error ? err.message : '角色资料暂时读不到'))
              .finally(() => setLoading(false));
          }} hitSlop={space.sm}>
            <Text style={[type.meta, { color: theme.her, marginTop: space.md }]}>重试</Text>
          </Pressable>
        </View>
      ) : (
        <View style={styles.body}>
          <View style={styles.heroWrap}>
            <InfoCardPortrait portrait={heroPortrait} size="hero" ratio="2:3" />
          </View>

          {/* 基础 */}
          <Text style={[styles.section, type.meta, { color: theme.text3 }]}>基础</Text>
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <InfoRow label="名字" value={name} />
            <Divider />
            <InfoRow label="关系" value={relationship || '—'} />
            <Divider />
            <InfoRow label="一句话" value={tagline || '—'} />
          </View>

          {/* 语气 */}
          <Text style={[styles.section, type.meta, { color: theme.text3 }]}>语气</Text>
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <StyleField label="单句上限（字）" value={form.maxChars} onChange={(v) => setForm((p) => ({ ...p, maxChars: v }))} />
            <StyleField label="单聊气泡数" value={form.maxBubbles} onChange={(v) => setForm((p) => ({ ...p, maxBubbles: v }))} />
            <StyleField label="多句上限（字）" value={form.multiMaxChars} onChange={(v) => setForm((p) => ({ ...p, multiMaxChars: v }))} />
            <StyleField label="多句气泡数" value={form.multiMaxBubbles} onChange={(v) => setForm((p) => ({ ...p, multiMaxBubbles: v }))} />
            <StyleField label="标点率（0–1）" value={form.punctuationRate} onChange={(v) => setForm((p) => ({ ...p, punctuationRate: v }))} />
            <StyleField label="表情率（0–1）" value={form.emojiRate} onChange={(v) => setForm((p) => ({ ...p, emojiRate: v }))} />
            <StyleField label="回复间隔（毫秒）" value={form.replyDelay} onChange={(v) => setForm((p) => ({ ...p, replyDelay: v }))} />
            <StyleField label="语气词（顿号分隔）" value={form.particles} onChange={(v) => setForm((p) => ({ ...p, particles: v }))} />
            <StyleField label="称谓（顿号分隔）" value={form.addressTerms} onChange={(v) => setForm((p) => ({ ...p, addressTerms: v }))} />
            <Pressable onPress={() => void saveStyle()} disabled={saving}>
              <View
                style={[
                  styles.saveBtn,
                  { backgroundColor: theme.accentSoft, borderWidth: 1, borderColor: theme.accent, opacity: saving ? 0.6 : 1 },
                ]}
              >
                {saving ? (
                  <ActivityIndicator size="small" color={theme.accent} />
                ) : (
                  <Text style={[styles.saveBtnText, { color: theme.text }]}>保存语气</Text>
                )}
              </View>
            </Pressable>
          </View>

          {/* 形象：默认展示二次元形象；用户可自己换一张（本地持久化，写满全部槽位） */}
          <Text style={[styles.section, type.meta, { color: theme.text3 }]}>她的样子</Text>
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <Pressable onPress={onPickPortrait} style={styles.dataRow} accessibilityRole="button">
              <View style={styles.dataRowLeft}>
                <Ionicons name="image-outline" size={18} color={theme.text2} />
                <Text style={[type.body, { color: theme.text, fontSize: 16 }]}>换一张她的形象</Text>
              </View>
              <Ionicons name="chevron-forward" size={15} color={theme.text3} />
            </Pressable>
            {portrait.customized ? (
              <>
                <Divider />
                <Pressable onPress={onResetPortrait} style={styles.dataRow} accessibilityRole="button">
                  <View style={styles.dataRowLeft}>
                    <Ionicons name="refresh-outline" size={18} color={theme.text2} />
                    <Text style={[type.body, { color: theme.text, fontSize: 16 }]}>换回默认的样子</Text>
                  </View>
                  <Ionicons name="chevron-forward" size={15} color={theme.text3} />
                </Pressable>
              </>
            ) : null}
          </View>

          {/* 数据 */}
          <Text style={[styles.section, type.meta, { color: theme.text3 }]}>数据</Text>
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <Pressable onPress={onResetThread} style={styles.dataRow}>
              <View style={styles.dataRowLeft}>
                <Ionicons name="refresh-outline" size={18} color={theme.danger} />
                <Text style={[type.body, { color: theme.danger, fontSize: 16 }]}>清空这段记忆</Text>
              </View>
              <Ionicons name="chevron-forward" size={15} color={theme.text3} />
            </Pressable>
            {deletable ? (
              <>
                <Divider />
                <Pressable onPress={onDeleteCharacter} style={styles.dataRow}>
                  <View style={styles.dataRowLeft}>
                    <Ionicons name="trash-outline" size={18} color={theme.danger} />
                    <Text style={[type.body, { color: theme.danger, fontSize: 16 }]}>删除她</Text>
                  </View>
                  <Ionicons name="chevron-forward" size={15} color={theme.text3} />
                </Pressable>
              </>
            ) : null}
          </View>

          <PrimaryButton label="进入聊天" onPress={() => onOpenChat(cid)} />
        </View>
      )}

      {toast ? (
        <View style={[styles.toast, { backgroundColor: theme.text }]}>
          <Text style={[type.meta, { color: theme.bg }]}>{toast}</Text>
        </View>
      ) : null}
    </Screen>
  );
}

function InfoRow({ label, value }: { label: string; value: string }) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.infoRow}>
      <Text style={[type.meta, { color: theme.text3, width: 76 }]}>{label}</Text>
      <Text style={[type.body, { color: theme.text, flex: 1 }]} numberOfLines={2}>{value}</Text>
    </View>
  );
}

function StyleField({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
}) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.fieldRow}>
      <Text style={[styles.fieldLabel, type.meta, { color: theme.text2 }]}>{label}</Text>
      <TextInput
        value={value}
        onChangeText={onChange}
        placeholderTextColor={theme.text3}
        autoCapitalize="none"
        style={[styles.fieldInput, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
      />
    </View>
  );
}

function Divider() {
  const { theme } = useTheme();
  return <View style={[styles.divider, { backgroundColor: theme.line }]} />;
}

const styles = StyleSheet.create({
  body: { paddingHorizontal: space.lg, paddingBottom: space.huge },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  heroWrap: { alignItems: 'center', paddingVertical: space.lg },
  section: { marginTop: space.xl, marginBottom: space.sm, letterSpacing: 0.6 },
  card: {
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    padding: space.lg,
    gap: space.sm,
  },
  infoRow: { flexDirection: 'row', alignItems: 'flex-start', gap: space.md, paddingVertical: space.xs },
  divider: { height: StyleSheet.hairlineWidth, marginVertical: space.xs },
  fieldRow: { gap: space.xs },
  fieldLabel: { marginBottom: space.xs },
  fieldInput: {
    height: 42,
    borderRadius: radius.input,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: space.md,
    fontSize: 14,
  },
  saveBtn: {
    height: 44,
    borderRadius: radius.button,
    alignItems: 'center',
    justifyContent: 'center',
    marginTop: space.md,
  },
  saveBtnText: { color: '#2D2B27', fontSize: 15, fontWeight: '600' },
  dataRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', paddingVertical: space.xs },
  dataRowLeft: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  toast: {
    position: 'absolute',
    bottom: space.huge,
    alignSelf: 'center',
    paddingHorizontal: 14,
    paddingVertical: 8,
    borderRadius: radius.pill,
  },
});
