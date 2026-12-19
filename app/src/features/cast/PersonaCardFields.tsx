/**
 * 人设卡（结构化卡面）分区（1.8.0，P1-3）。
 *
 * - 进入时 GET /persona-card 回读回填；保存走 PUT /persona-card，成功后再次回读刷新。
 * - 保存有真实回执：loading / 成功 toast / 失败 Alert（后端 message 直出，不吞异常）。
 * - 脏值检测：未改不允许提交；改完才点亮保存按钮。
 * - 字段口径对齐后端 CharaCardV2（models.py:38-63），不写 GET 未返回的槽位。
 */

import React, { useCallback, useEffect, useState } from 'react';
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

import {
  getPersonaCard,
  putPersonaCard,
  type PersonaCardPayload,
} from '../../api/characterApi';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space, touch } from '../../theme/tokens';
import {
  addListItem,
  isPersonaCardDirty,
  personaCardFormFromCard,
  personaCardSubmitFromForm,
  removeListItem,
  updateListItem,
  type PersonaCardForm,
} from './personaCardModel';

interface PersonaCardFieldsProps {
  cid: string;
  onSaved?: () => void;
}

export function PersonaCardFields({ cid, onSaved }: PersonaCardFieldsProps) {
  const { theme, type } = useTheme();

  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const [form, setForm] = useState<PersonaCardForm>(() => personaCardFormFromCard(null));
  const [original, setOriginal] = useState<PersonaCardPayload | null>(null);

  const hydrate = useCallback((card: PersonaCardPayload) => {
    setOriginal(card);
    setForm(personaCardFormFromCard(card));
  }, []);

  const reload = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const card = await getPersonaCard(cid);
      hydrate(card);
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : '人设卡暂时读不到');
    } finally {
      setLoading(false);
    }
  }, [cid, hydrate]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const showToast = (message: string) => {
    setToast(message);
    setTimeout(() => setToast(null), 1800);
  };

  const dirty = original !== null && isPersonaCardDirty(form, original);

  const save = async () => {
    if (saving || !dirty || !original) return;
    const payload = personaCardSubmitFromForm(form, original);
    setSaving(true);
    try {
      await putPersonaCard(cid, payload);
      await reload();
      showToast('人设卡已保存');
      onSaved?.();
    } catch (err) {
      Alert.alert('没保存', err instanceof Error ? err.message : '再试一次。');
    } finally {
      setSaving(false);
    }
  };

  const patchList = (index: number, text: string) =>
    setForm((p) => updateListItem(p, 'tags', index, text));
  const appendList = () => setForm((p) => addListItem(p, 'tags'));
  const dropList = (index: number) => setForm((p) => removeListItem(p, 'tags', index));

  if (loading) {
    return (
      <View style={styles.center}>
        <ActivityIndicator size="small" color={theme.accent} />
      </View>
    );
  }

  if (loadError) {
    return (
      <View style={styles.center}>
        <Text style={[type.meta, { color: theme.text2 }]}>{loadError}</Text>
        <Pressable onPress={() => void reload()} hitSlop={space.sm}>
          <Text style={[type.meta, { color: theme.her, marginTop: space.sm }]}>重试</Text>
        </Pressable>
      </View>
    );
  }

  return (
    <View style={styles.body}>
      <RowField
        label="名字"
        value={form.name}
        onChange={(v) => setForm((p) => ({ ...p, name: v }))}
        placeholder="她叫什么"
      />

      <TallField
        label="描述"
        value={form.description}
        onChange={(v) => setForm((p) => ({ ...p, description: v }))}
        placeholder="一句话说清她是谁"
      />

      <TallField
        label="性格"
        value={form.personality}
        onChange={(v) => setForm((p) => ({ ...p, personality: v }))}
        placeholder="慢热、体贴、有点黏人"
      />

      <TallField
        label="背景"
        value={form.scenario}
        onChange={(v) => setForm((p) => ({ ...p, scenario: v }))}
        placeholder="她们所处的场景与关系背景"
      />

      <TallField
        label="开场对白"
        value={form.first_mes}
        onChange={(v) => setForm((p) => ({ ...p, first_mes: v }))}
        placeholder="她主动开口时说的第一句"
      />

      <TallField
        label="示例对话"
        value={form.mes_example}
        onChange={(v) => setForm((p) => ({ ...p, mes_example: v }))}
        placeholder="她真的会说的话，一句一条"
      />

      <TallField
        label="创作备注"
        value={form.creator_notes}
        onChange={(v) => setForm((p) => ({ ...p, creator_notes: v }))}
        placeholder="写给自己看的备注，她不会照着说"
      />

      <ListEditor
        label="标签"
        hint="去重后保存"
        items={form.tags}
        onChange={patchList}
        onAdd={appendList}
        onRemove={dropList}
        placeholder="温柔、独立"
      />

      <Pressable onPress={() => void save()} disabled={saving || !dirty} accessibilityRole="button">
        <View
          style={[
            styles.saveBtn,
            {
              backgroundColor: theme.accentSoft,
              borderWidth: 1,
              borderColor: theme.accent,
              opacity: saving || !dirty ? 0.5 : 1,
            },
          ]}
        >
          {saving ? (
            <ActivityIndicator size="small" color={theme.accent} />
          ) : (
            <Text style={[styles.saveBtnText, { color: theme.text }]}>保存人设卡</Text>
          )}
        </View>
      </Pressable>

      {toast ? (
        <Text style={[type.meta, { color: theme.success, marginTop: space.sm }]}>{toast}</Text>
      ) : null}
    </View>
  );
}

// ── 子控件 ─────────────────────────────────────────────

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

function ListEditor({
  label,
  hint,
  items,
  onChange,
  onAdd,
  onRemove,
  placeholder,
}: {
  label: string;
  hint: string;
  items: string[];
  onChange: (index: number, text: string) => void;
  onAdd: () => void;
  onRemove: (index: number) => void;
  placeholder?: string;
}) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.listBlock}>
      <View style={styles.listLabelRow}>
        <Text style={[type.meta, { color: theme.text3 }]}>{label}</Text>
        <Text style={[type.meta, { color: theme.text3, fontSize: 11 }]}>{hint}</Text>
      </View>

      {items.map((item, index) => (
        <View key={`${index}-${item}`} style={styles.listRow}>
          <TextInput
            value={item}
            onChangeText={(v) => onChange(index, v)}
            placeholder={placeholder}
            placeholderTextColor={theme.text3}
            autoCapitalize="none"
            style={[styles.listInput, { color: theme.text, borderColor: theme.line, minHeight: 42 }]}
          />
          <Pressable
            onPress={() => onRemove(index)}
            hitSlop={space.sm}
            accessibilityRole="button"
            accessibilityLabel="删除这一条"
          >
            <Ionicons name="close-circle-outline" size={20} color={theme.text3} />
          </Pressable>
        </View>
      ))}

      <Pressable onPress={onAdd} hitSlop={space.sm} accessibilityRole="button">
        <Text style={[type.meta, { color: theme.accent }]}>＋ 添加一条</Text>
      </Pressable>
    </View>
  );
}

const styles = StyleSheet.create({
  body: { gap: space.md },
  center: { paddingVertical: space.lg, alignItems: 'center' },
  rowField: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    minHeight: 44,
    paddingVertical: 10,
  },
  rowInput: { flex: 1, fontSize: 16, paddingVertical: 4, textAlign: 'right' },
  tallRow: { flexDirection: 'row', alignItems: 'flex-start', gap: space.md, paddingVertical: space.xs },
  tallInput: { flex: 1, fontSize: 15, lineHeight: 21, textAlignVertical: 'top', paddingVertical: 0 },
  listBlock: { gap: space.sm, paddingVertical: space.xs },
  listLabelRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  listRow: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
  listInput: {
    flex: 1,
    borderRadius: radius.input,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: space.md,
    fontSize: 15,
    lineHeight: 21,
    textAlignVertical: 'top',
  },
  saveBtn: {
    height: touch.min,
    borderRadius: radius.button,
    alignItems: 'center',
    justifyContent: 'center',
    marginTop: space.sm,
  },
  saveBtnText: { fontSize: 15, fontWeight: '600' },
});
