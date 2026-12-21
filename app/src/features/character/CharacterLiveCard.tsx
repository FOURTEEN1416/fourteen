/**
 * 对话中的实时设定卡：随 interview draft 更新；可折叠，不挡消息。
 * 折叠态只露头像占位 / 名字 / 关系 / 一句话；展开态补性格、语气、口头禅、世界。
 */

import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';
import type { InterviewDraft } from '../../shared/contracts';
import { InfoCard } from '../../components/InfoCard';
import { draftOneLiner } from './interviewModel';

interface CharacterLiveCardProps {
  draft: InterviewDraft;
  collapsed: boolean;
  onToggle: () => void;
}

export function CharacterLiveCard({ draft, collapsed, onToggle }: CharacterLiveCardProps) {
  const { theme, type } = useTheme();
  const name = draft.name.trim() || '未命名';
  const relationship = draft.relationship.trim() || '唯一的你';
  const oneLiner = draftOneLiner(draft);

  return (
    <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
      <Pressable
        onPress={onToggle}
        hitSlop={space.sm}
        accessibilityRole="button"
        accessibilityState={{ expanded: !collapsed }}
        style={styles.header}
      >
        <InfoCard name={name} relationship={relationship} size="list" />
        <View style={styles.headerText}>
          <Text style={[type.nav, { color: theme.text }]} numberOfLines={1}>
            {name}
          </Text>
          <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]} numberOfLines={1}>
            {relationship}
          </Text>
          {!collapsed ? (
            <Text style={[type.meta, { color: theme.text2, marginTop: space.xs }]} numberOfLines={2}>
              {oneLiner || '她还在慢慢长出来，先聊几句。'}
            </Text>
          ) : null}
        </View>
        <Ionicons
          name={collapsed ? 'chevron-down' : 'chevron-up'}
          size={18}
          color={theme.text3}
        />
      </Pressable>

      {!collapsed ? (
        <View style={styles.body}>
          {draft.personality.trim() ? (
            <Field label="性格" value={draft.personality.trim()} />
          ) : null}
          {draft.speaking_style.trim() ? (
            <Field label="语气" value={draft.speaking_style.trim()} />
          ) : null}
          {draft.catchphrases.length > 0 ? (
            <View style={styles.chipRow}>
              {draft.catchphrases.slice(0, 6).map((phrase) => (
                <View
                  key={phrase}
                  style={[styles.chip, { backgroundColor: theme.accentSoft, borderColor: theme.line }]}
                >
                  <Text style={[type.meta, { color: theme.accent }]}>{phrase}</Text>
                </View>
              ))}
            </View>
          ) : null}
          {draft.world.trim() ? <Field label="世界" value={draft.world.trim()} /> : null}
        </View>
      ) : null}
    </View>
  );
}

function Field({ label, value }: { label: string; value: string }) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.field}>
      <Text style={[type.meta, { color: theme.text3, width: 56 }]}>{label}</Text>
      <Text style={[type.body, { color: theme.text, flex: 1 }]} numberOfLines={3}>
        {value}
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  card: {
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    overflow: 'hidden',
    marginHorizontal: space.md,
    marginTop: space.sm,
  },
  header: { flexDirection: 'row', alignItems: 'center', gap: space.md, padding: space.md },
  headerText: { flex: 1, minWidth: 0 },
  body: { paddingHorizontal: space.md, paddingBottom: space.md, gap: space.sm },
  field: { flexDirection: 'row', alignItems: 'flex-start', gap: space.md },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm },
  chip: {
    paddingHorizontal: space.md,
    height: 32,
    borderRadius: radius.button,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
});
