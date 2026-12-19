/**
 * 角色资料页（1.8.0，P0-3 / P1-1 / P1-9）。
 *
 * 分区：
 * - 基础：名字 / 关系 / 描述 / 关系标签（PATCH /profile）。
 * - 人设：性格 / 锚点 / 示例对话 / 系统提示词（见 PersonaFields）。
 * - 人设卡：结构化卡面字段（见 PersonaCardFields，GET/PUT /persona-card）。
 * - 语气：句长 / 气泡数 / 标点 / 表情 / 语气词 / 称谓 / 回复间隔（既有风格配置）。
 * - 声音：音色目录 / 试听 / 绑定解绑（见 VoicePicker）。
 * - 数据：清空记忆、角色资产入口、删除角色。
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
import { patchProfile } from '../../api/characterApi';
import { AppBar, PrimaryButton, Screen } from '../../components/ui';
import { InfoCardPortrait } from '../../components/InfoCard';
import { usePortrait, usePortraitEditing } from '../../lib/portrait';
import { useAppNavigate } from '../../navigation/appNavigate';
import type { CharacterSummary, StyleProfile } from '../../shared/contracts';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';
import { PersonaCardFields } from './PersonaCardFields';
import { PersonaFields } from './PersonaFields';
import { VoicePicker } from './VoicePicker';

interface Props {
  cid: string;
  onBack: () => void;
  onOpenChat: (cid: string) => void;
}

interface BasicForm {
  name: string;
  relationship: string;
  description: string;
  relationTags: string;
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

function tagList(card: Record<string, unknown>): string[] {
  const raw = Array.isArray(card.relation_tags)
    ? card.relation_tags
    : Array.isArray(card.tags)
      ? card.tags
      : [];
  return raw.map(String).filter(Boolean);
}

export default function ProfileScreen({ cid, onBack, onOpenChat }: Props) {
  const { theme, type } = useTheme();
  const go = useAppNavigate();
  const portrait = usePortraitEditing(cid);

  const [summary, setSummary] = useState<CharacterSummary | null>(null);
  const [style, setStyle] = useState<StyleProfile | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [basicSaving, setBasicSaving] = useState(false);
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

  const [basic, setBasic] = useState<BasicForm>({
    name: '',
    relationship: '',
    description: '',
    relationTags: '',
  });

  const hydrateBasic = (detail: CharacterSummary & { card?: Record<string, unknown> }) => {
    const detailCard = (detail.card ?? {}) as Record<string, unknown>;
    setBasic({
      name: detail.name,
      relationship: detail.relationship,
      description: String(detailCard.description ?? detail.tagline ?? ''),
      relationTags: tagList(detailCard).join('、'),
    });
  };

  const reloadSummary = async () => {
    const detail = await getCharacter(cid);
    setSummary(detail);
    hydrateBasic(detail);
  };

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError(null);
    Promise.all([getCharacter(cid), getCharacterStyle(cid)])
      .then(([charRes, styleRes]) => {
        if (!alive) return;
        setSummary(charRes);
        hydrateBasic(charRes);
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

  const saveBasic = async () => {
    if (basicSaving) return;
    const patch = {
      name: basic.name.trim(),
      relationship: basic.relationship.trim(),
      description: basic.description.trim(),
      relation_tags: splitList(basic.relationTags),
    };
    setBasicSaving(true);
    try {
      await patchProfile(cid, patch);
      await reloadSummary();
      showToast('资料已保存');
    } catch (err) {
      Alert.alert('没保存', err instanceof Error ? err.message : '再试一次。');
    } finally {
      setBasicSaving(false);
    }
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

  const openAssets = () =>
    go(`/cast/${cid}/assets`, () => showToast('角色资产页暂时没准备好'));

  return (
    <Screen padded={false} scroll>
      <AppBar title={name || '角色'} onBack={onBack} />

      {loading ? (
        <View style={styles.center}>
          <ActivityIndicator size="large" color={theme.accent} />
        </View>
      ) : error ? (
        <View style={styles.center}>
          <Text style={[type.body, { color: theme.text2 }]}>{error}</Text>
          <Pressable
            onPress={() => {
              setLoading(true);
              setError(null);
              Promise.all([getCharacter(cid), getCharacterStyle(cid)])
                .then(([charRes, styleRes]) => {
                  setSummary(charRes);
                  hydrateBasic(charRes);
                  setStyle(styleRes.style);
                })
                .catch((err) => setError(err instanceof Error ? err.message : '角色资料暂时读不到'))
                .finally(() => setLoading(false));
            }}
            hitSlop={space.sm}
          >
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
            <RowField
              label="名字"
              value={basic.name}
              onChange={(v) => setBasic((p) => ({ ...p, name: v }))}
              placeholder="她叫什么"
            />
            <Divider />
            <RowField
              label="关系"
              value={basic.relationship}
              onChange={(v) => setBasic((p) => ({ ...p, relationship: v }))}
              placeholder="恋人 / 老同学 / 邻居"
            />
            <Divider />
            <TallField
              label="描述"
              value={basic.description}
              onChange={(v) => setBasic((p) => ({ ...p, description: v }))}
              placeholder="一句话说清她是谁"
            />
            <Divider />
            <RowField
              label="关系标签"
              value={basic.relationTags}
              onChange={(v) => setBasic((p) => ({ ...p, relationTags: v }))}
              placeholder="顿号分隔，如：温柔、独立"
            />
            <Pressable onPress={() => void saveBasic()} disabled={basicSaving} accessibilityRole="button">
              <View
                style={[
                  styles.saveBtn,
                  {
                    backgroundColor: theme.accentSoft,
                    borderWidth: 1,
                    borderColor: theme.accent,
                    opacity: basicSaving ? 0.5 : 1,
                  },
                ]}
              >
                {basicSaving ? (
                  <ActivityIndicator size="small" color={theme.accent} />
                ) : (
                  <Text style={[styles.saveBtnText, { color: theme.text }]}>保存资料</Text>
                )}
              </View>
            </Pressable>
          </View>

          {/* 人设 */}
          <Text style={[styles.section, type.meta, { color: theme.text3 }]}>人设</Text>
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <PersonaFields cid={cid} />
          </View>

          {/* 人设卡（结构化卡面） */}
          <Text style={[styles.section, type.meta, { color: theme.text3 }]}>人设卡</Text>
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <PersonaCardFields cid={cid} />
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

          {/* 声音 */}
          <Text style={[styles.section, type.meta, { color: theme.text3 }]}>声音</Text>
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <VoicePicker cid={cid} />
          </View>

          {/* 她的样子：默认展示二次元形象；用户可自己换一张（本地持久化，写满全部槽位） */}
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
            <Pressable onPress={openAssets} style={styles.dataRow}>
              <View style={styles.dataRowLeft}>
                <Ionicons name="albums-outline" size={18} color={theme.text2} />
                <Text style={[type.body, { color: theme.text, fontSize: 16 }]}>角色资产</Text>
              </View>
              <Ionicons name="chevron-forward" size={15} color={theme.text3} />
            </Pressable>
            <Divider />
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

function RowField({
  label,
  value,
  onChange,
  placeholder,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
}) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.rowField}>
      <Text style={[type.meta, { color: theme.text3, width: 64 }]}>{label}</Text>
      <TextInput
        value={value}
        onChangeText={onChange}
        placeholder={placeholder}
        placeholderTextColor={theme.text3}
        autoCapitalize="none"
        style={[styles.rowInput, { color: theme.text }]}
      />
    </View>
  );
}

function TallField({
  label,
  value,
  onChange,
  placeholder,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
}) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.tallRow}>
      <Text style={[type.meta, { color: theme.text3, width: 64, paddingTop: 4 }]}>{label}</Text>
      <TextInput
        value={value}
        onChangeText={onChange}
        placeholder={placeholder}
        placeholderTextColor={theme.text3}
        multiline
        autoCapitalize="none"
        style={[styles.tallInput, { color: theme.text, minHeight: 56 }]}
      />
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
  rowField: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    minHeight: 44,
    paddingVertical: 10,
  },
  rowInput: { flex: 1, fontSize: 16, paddingVertical: 4, textAlign: 'right' },
  tallRow: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    gap: space.md,
    paddingHorizontal: 0,
    paddingVertical: 12,
  },
  tallInput: { flex: 1, fontSize: 15, lineHeight: 21, paddingVertical: 0, textAlignVertical: 'top' },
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
