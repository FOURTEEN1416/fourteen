/**
 * 转发目标选择面板（1.8.0）：选择要转发到的角色会话或群聊。
 * 单条转发与批量转发共用；选定目标后由壳层调用 forwardMessage / batchMessages。
 */

import React, { useMemo, useState } from 'react';
import {
  Modal,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import type { TargetKind } from '../../api/chatManageApi';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';
import { useSheetBottomPad } from '../../lib/useSheetInset';
import { PortraitAvatar } from './PortraitAvatar';

export interface ForwardTarget {
  kind: TargetKind;
  id: string;
  title: string;
  subtitle: string;
  /** 群聊叠头像成员 id */
  stack?: string[];
}

interface ForwardSheetProps {
  visible: boolean;
  targets: ForwardTarget[];
  onClose: () => void;
  onSelect: (target: ForwardTarget) => void;
}

export function ForwardSheet({ visible, targets, onClose, onSelect }: ForwardSheetProps) {
  const { theme, type } = useTheme();
  const [filter, setFilter] = useState('');
  const bottomPad = useSheetBottomPad();

  const filtered = useMemo(() => {
    const q = filter.trim().toLowerCase();
    if (!q) return targets;
    return targets.filter(
      (t) => t.title.toLowerCase().includes(q) || t.subtitle.toLowerCase().includes(q),
    );
  }, [targets, filter]);

  return (
    <Modal transparent visible={visible} animationType="slide" onRequestClose={onClose}>
      <Pressable style={[styles.backdrop, { backgroundColor: theme.overlay }]} onPress={onClose}>
        <View style={[styles.sheet, { backgroundColor: theme.surface, borderTopColor: theme.hair, paddingBottom: bottomPad }]}>
          <Text style={[type.nav, { color: theme.text, textAlign: 'center', paddingVertical: space.md }]}>
            转发到
          </Text>

          <View style={[styles.searchBox, { backgroundColor: theme.surface2, borderColor: theme.line }]}>
            <Ionicons name="search" size={15} color={theme.text3} />
            <TextInput
              value={filter}
              onChangeText={setFilter}
              placeholder="搜索会话"
              placeholderTextColor={theme.text3}
              style={[styles.searchInput, { color: theme.text }]}
              autoCorrect={false}
            />
          </View>

          <ScrollView style={styles.list} keyboardShouldPersistTaps="handled">
            {filtered.map((target) => (
              <Pressable
                key={`${target.kind}:${target.id}`}
                onPress={() => onSelect(target)}
                accessibilityRole="button"
                accessibilityLabel={`转发到 ${target.title}`}
                style={styles.row}
              >
                <View style={styles.avatarSlot}>
                  {target.stack && target.stack.length > 0 ? (
                    <View style={styles.stack}>
                      {target.stack.slice(0, 2).map((id, i) => (
                        <View key={id} style={[i > 0 ? { marginLeft: -10 } : null]}>
                          <PortraitAvatar cid={id} name={target.title} size={38} />
                        </View>
                      ))}
                    </View>
                  ) : (
                    <PortraitAvatar cid={target.id} name={target.title} size={42} />
                  )}
                </View>
                <View style={styles.body}>
                  <Text style={[type.body, { color: theme.text }]} numberOfLines={1}>
                    {target.title}
                  </Text>
                  {target.subtitle ? (
                    <Text style={[type.meta, { color: theme.text3 }]} numberOfLines={1}>
                      {target.subtitle}
                    </Text>
                  ) : null}
                </View>
                <Ionicons name="chevron-forward" size={18} color={theme.text3} />
              </Pressable>
            ))}
            {filtered.length === 0 ? (
              <Text style={[type.meta, { color: theme.text3, textAlign: 'center', paddingVertical: space.xl }]}>
                没有匹配的会话
              </Text>
            ) : null}
          </ScrollView>
        </View>
      </Pressable>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: { flex: 1, justifyContent: 'flex-end' },
  sheet: {
    borderTopWidth: 0.5,
    borderTopLeftRadius: radius.lg,
    borderTopRightRadius: radius.lg,
    maxHeight: '72%',
  },
  searchBox: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    marginHorizontal: space.md,
    marginBottom: space.sm,
    height: 36,
    borderRadius: radius.input,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: space.md,
  },
  searchInput: { flex: 1, fontSize: 14, paddingVertical: 0 },
  list: { paddingHorizontal: space.md },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    paddingVertical: space.md,
  },
  avatarSlot: { width: 64, alignItems: 'center', justifyContent: 'center' },
  stack: { flexDirection: 'row', alignItems: 'center' },
  body: { flex: 1, minWidth: 0 },
});
