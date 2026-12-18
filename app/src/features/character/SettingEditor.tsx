/**
 * 可编辑设定卡：interview 采集完 → 调 previewCharacter 出草稿后，在此改
 * 名字 / 关系 / 性格 / 语气 / 口头禅 / 她会怎么说；确认走现有 createCharacter 链路。
 */

import React, { useState } from 'react';
import { Alert, Pressable, StyleSheet, Text, TextInput, View } from 'react-native';

import { useTheme } from '../../theme/ThemeProvider';
import { radius, space, touch } from '../../theme/tokens';
import type { CharacterDraft } from '../../shared/contracts';
import { PrimaryButton } from '../../components/ui';
import PreviewCard from './PreviewCard';
import { splitLines, splitList } from './importUtils';

interface SettingEditorProps {
  draft: CharacterDraft;
  saving: boolean;
  onConfirm: (draft: CharacterDraft) => void;
  onCancel: () => void;
}

export function SettingEditor({ draft, saving, onConfirm, onCancel }: SettingEditorProps) {
  const { theme, type } = useTheme();
  const [name, setName] = useState(draft.name);
  const [relationship, setRelationship] = useState(draft.relationship);
  const [personality, setPersonality] = useState(draft.personality);
  const [speakingStyle, setSpeakingStyle] = useState(draft.speaking_style);
  const [anchorsText, setAnchorsText] = useState(draft.anchors.join('、'));
  const [dialoguesText, setDialoguesText] = useState(draft.example_dialogues.join('\n'));

  const handleConfirm = () => {
    if (!name.trim()) {
      Alert.alert('先给她起个名字', '名字不能为空。');
      return;
    }
    onConfirm({
      name: name.trim(),
      description: personality.trim(),
      relationship: relationship.trim(),
      personality: personality.trim(),
      speaking_style: speakingStyle.trim(),
      anchors: splitList(anchorsText),
      example_dialogues: splitLines(dialoguesText),
      source: 'ai-chat',
      avatar_url: '',
    });
  };

  return (
    <View style={styles.wrap}>
      <View style={styles.previewWrap}>
        <PreviewCard
          name={name}
          relationship={relationship}
          status={personality.trim() || speakingStyle.trim()}
          prompts={splitList(anchorsText)}
        />
      </View>

      <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
        <RowField label="名字" value={name} onChange={setName} placeholder="她叫什么" />
        <Divider />
        <RowField label="关系" value={relationship} onChange={setRelationship} placeholder="恋人 / 老同学 / 邻居" />
        <Divider />
        <TallField label="性格" value={personality} onChange={setPersonality} placeholder="慢热、体贴、有点黏人" />
        <Divider />
        <TallField label="语气" value={speakingStyle} onChange={setSpeakingStyle} placeholder="句子短、爱用语气词、会主动反问" />
        <Divider />
        <TallField
          label="口头禅"
          value={anchorsText}
          onChange={setAnchorsText}
          placeholder="顿号分隔，如：你先睡、别熬夜"
        />
        <Divider />
        <TallField
          label="她会怎么说"
          value={dialoguesText}
          onChange={setDialoguesText}
          placeholder={'每行一句，如：\n今天过得怎么样\n记得照顾好自己'}
          tall
        />
      </View>

      <View style={styles.actions}>
        <PrimaryButton
          label={saving ? '带她回来…' : '就这样，带她回来'}
          disabled={saving}
          onPress={handleConfirm}
        />
        <Pressable
          onPress={onCancel}
          hitSlop={space.sm}
          accessibilityRole="button"
          style={styles.cancel}
        >
          <Text style={[type.meta, { color: theme.text2 }]}>再聊聊，先不定下来</Text>
        </Pressable>
      </View>
    </View>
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
      <Text style={[type.body, { color: theme.text3, fontSize: 15, width: 64 }]}>{label}</Text>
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
  tall,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  tall?: boolean;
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
        style={[styles.tallInput, { color: theme.text, minHeight: tall ? 76 : 56 }]}
      />
    </View>
  );
}

function Divider() {
  const { theme } = useTheme();
  return <View style={[styles.divider, { backgroundColor: theme.line }]} />;
}

const styles = StyleSheet.create({
  wrap: { paddingBottom: space.xl, gap: space.md },
  previewWrap: { alignItems: 'center', paddingVertical: space.md },
  card: { borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, overflow: 'hidden' },
  rowField: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    minHeight: touch.min,
    paddingHorizontal: space.lg,
    paddingVertical: 10,
  },
  rowInput: { flex: 1, fontSize: 16, paddingVertical: 4, textAlign: 'right' },
  tallRow: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    gap: space.md,
    paddingHorizontal: space.lg,
    paddingVertical: 12,
  },
  tallInput: { flex: 1, fontSize: 15, lineHeight: 21, paddingVertical: 0, textAlignVertical: 'top' },
  divider: { height: StyleSheet.hairlineWidth, marginLeft: space.lg },
  actions: { gap: space.sm, paddingHorizontal: space.lg },
  cancel: { alignItems: 'center', justifyContent: 'center', paddingVertical: space.md },
});
