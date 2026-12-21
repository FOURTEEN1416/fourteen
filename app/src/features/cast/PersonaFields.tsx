/**
 * 人设分区（1.8.0，P0-3）：性格 / 锚点 / 示例对话 / 系统提示词。
 *
 * - 受控表单：进入时 GET /persona 回读；保存走 PUT /persona，成功后再次回读刷新。
 * - 保存有真实回执：loading / 成功 toast / 失败 Alert（后端 message 直出，不吞异常）。
 * - 脏值检测：未改不允许提交；改完才点亮保存按钮。
 * - 性格导线口径是字典：表单折叠成文本，写回时按创建链路口径落 `{ 性格: 文本 }`。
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
  getPersona,
  putPersona,
  type PersonaPayload,
} from '../../api/characterApi';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space, touch } from '../../theme/tokens';
import {
  addListItem,
  isPersonaDirty,
  personaFormFromPersona,
  personaPayloadFromForm,
  removeListItem,
  updateListItem,
  type PersonaFormState,
  type PersonaListKey,
} from './personaModel';

interface PersonaFieldsProps {
  cid: string;
  onSaved?: () => void;
}

export function PersonaFields({ cid, onSaved }: PersonaFieldsProps) {
  const { theme, type } = useTheme();

  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const [form, setForm] = useState<PersonaFormState>(() => personaFormFromPersona(null));
  const [original, setOriginal] = useState<PersonaPayload | null>(null);

  const hydrate = useCallback((persona: PersonaPayload) => {
    setOriginal(persona);
    setForm(personaFormFromPersona(persona));
  }, []);

  const reload = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const persona = await getPersona(cid);
      hydrate(persona);
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : '人设暂时读不到');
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

  const dirty = original !== null && isPersonaDirty(form, original);

  const save = async () => {
    if (saving || !dirty || !original) return;
    const payload = personaPayloadFromForm(form);
    setSaving(true);
    try {
      const refreshed = await putPersona(cid, payload);
      hydrate(refreshed);
      showToast('人设已保存');
      onSaved?.();
    } catch (err) {
      Alert.alert('没保存', err instanceof Error ? err.message : '再试一次。');
    } finally {
      setSaving(false);
    }
  };

  const patchList = (key: PersonaListKey, index: number, text: string) =>
    setForm((p) => updateListItem(p, key, index, text));
  const appendList = (key: PersonaListKey) => setForm((p) => addListItem(p, key));
  const dropList = (key: PersonaListKey, index: number) =>
    setForm((p) => removeListItem(p, key, index));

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
      <TallField
        label="性格"
        value={form.personality}
        onChange={(v) => setForm((p) => ({ ...p, personality: v }))}
        placeholder="慢热、体贴、有点黏人"
      />

      <ListEditor
        label="锚点 / 口头禅"
        hint="她常挂在嘴边的短句，去重后保存"
        items={form.anchors}
        onChange={(i, v) => patchList('anchors', i, v)}
        onAdd={() => appendList('anchors')}
        onRemove={(i) => dropList('anchors', i)}
        placeholder="别熬夜"
        tall
      />

      <ListEditor
        label="示例对话"
        hint="她真的会说的话，一行一句"
        items={form.exampleDialogues}
        onChange={(i, v) => patchList('exampleDialogues', i, v)}
        onAdd={() => appendList('exampleDialogues')}
        onRemove={(i) => dropList('exampleDialogues', i)}
        placeholder="今天过得怎么样"
        tall
      />

      <TallField
        label="系统提示词"
        value={form.system_prompt}
        onChange={(v) => setForm((p) => ({ ...p, system_prompt: v }))}
        placeholder="进阶补充；留空则不覆盖默认设定"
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
            <Text style={[styles.saveBtnText, { color: theme.text }]}>保存人设</Text>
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
        style={[styles.tallInput, { color: theme.text, minHeight: 64 }]}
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
  tall,
}: {
  label: string;
  hint: string;
  items: string[];
  onChange: (index: number, text: string) => void;
  onAdd: () => void;
  onRemove: (index: number) => void;
  placeholder?: string;
  tall?: boolean;
}) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.listBlock}>
      <View style={styles.listLabelRow}>
        <Text style={[type.meta, { color: theme.text3 }]}>{label}</Text>
        <Text style={[type.meta, { color: theme.text3, fontSize: 11 }]}>{hint}</Text>
      </View>

      {items.map((item, index) => (
        <View
          key={`${index}-${item}`}
          style={[styles.listRow, { alignItems: tall ? 'flex-start' : 'center' }]}
        >
          <TextInput
            value={item}
            onChangeText={(v) => onChange(index, v)}
            placeholder={placeholder}
            placeholderTextColor={theme.text3}
            multiline={tall}
            autoCapitalize="none"
            style={[
              styles.listInput,
              { color: theme.text, borderColor: theme.line, minHeight: tall ? 56 : 44 },
            ]}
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
  tallRow: { flexDirection: 'row', alignItems: 'flex-start', gap: space.md, paddingVertical: space.xs },
  tallInput: { flex: 1, fontSize: 16, lineHeight: 23, textAlignVertical: 'top', paddingVertical: 0, minHeight: 56 },
  listBlock: { gap: space.sm, paddingVertical: space.xs },
  listLabelRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  listRow: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
  listInput: {
    flex: 1,
    borderRadius: radius.input,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: space.md,
    fontSize: 16,
    lineHeight: 23,
    textAlignVertical: 'top',
  },
  saveBtn: {
    height: touch.min,
    borderRadius: radius.button,
    alignItems: 'center',
    justifyContent: 'center',
    marginTop: space.sm,
  },
  saveBtnText: { fontSize: 16, fontWeight: '600' },
});
