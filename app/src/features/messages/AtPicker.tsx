/**
 * @ 成员选择器（1.8.0 P0-4）。
 *
 * 受控组件：由 Composer 挂载（主控接线），本组件只负责：
 * - 按名字搜索群成员；
 * - 点选回调 `onPick(name)`，插入文本为 `@名字 `（见 mentionTag）；
 * - 纸感浮层，点遮罩 / 返回关闭。
 *
 * 成员来源：群资料 / bootstrap 角色集合；类型与群域同形。
 */

import React, { useEffect, useState } from 'react';
import {
  Modal,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';

import { PortraitAvatar } from './PortraitAvatar';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';
import { useSheetBottomPad } from '../../lib/useSheetInset';

/** 被提到的成员（character_id 与群成员口径一致） */
export interface AtMember {
  character_id: string;
  name: string;
  avatar?: string;
}

/** 插入输入栏的 @ 文本：`@名字 `（末尾留空格，便于继续打字）。 */
export function mentionTag(name: string): string {
  return `@${name} `;
}

/** 按名字大小写不敏感过滤；空查询返回全量。纯函数，便于测试。 */
export function filterAtMembers(members: AtMember[], query: string): AtMember[] {
  const q = query.trim().toLowerCase();
  if (!q) return members;
  return members.filter((m) => m.name.toLowerCase().includes(q));
}

export interface AtPickerProps {
  /** 浮层是否可见（受控）。 */
  visible: boolean;
  /** 当前群可提到的成员。 */
  members: AtMember[];
  /** 点选成员：回传成员名，由调用方拼进输入文本。 */
  onPick: (name: string) => void;
  /** 关闭浮层。 */
  onClose: () => void;
}

export function AtPicker({ visible, members, onPick, onClose }: AtPickerProps) {
  const { theme, type } = useTheme();
  const [query, setQuery] = useState('');
  const bottomPad = useSheetBottomPad();

  // 每次打开重置搜索词，避免上一次输入残留。
  useEffect(() => {
    if (visible) setQuery('');
  }, [visible]);

  const list = filterAtMembers(members, query);

  return (
    <Modal transparent visible={visible} animationType="fade" onRequestClose={onClose}>
      <Pressable style={[styles.backdrop, { backgroundColor: theme.overlay }]} onPress={onClose}>
        <View
          style={[
            styles.panel,
            { backgroundColor: theme.surface, borderTopColor: theme.line, paddingBottom: bottomPad },
          ]}
        >
          <TextInput
            value={query}
            onChangeText={setQuery}
            placeholder="搜索成员"
            placeholderTextColor={theme.text3}
            autoCorrect={false}
            style={[
              styles.search,
              type.body,
              { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line },
            ]}
          />

          <ScrollView keyboardShouldPersistTaps="handled" style={styles.list}>
            {list.map((member) => (
              <Pressable
                key={member.character_id}
                onPress={() => {
                  onPick(member.name);
                  onClose();
                }}
                accessibilityRole="button"
                accessibilityLabel={`提到 ${member.name}`}
                style={({ pressed }) => [styles.item, { opacity: pressed ? 0.6 : 1 }]}
              >
                <PortraitAvatar cid={member.character_id} name={member.name} size={36} />
                <Text style={[type.body, { color: theme.text, flex: 1 }]} numberOfLines={1}>
                  {member.name}
                </Text>
              </Pressable>
            ))}
            {list.length === 0 ? (
              <Text style={[type.meta, { color: theme.text3, textAlign: 'center', paddingVertical: space.lg }]}>
                没有可提到的人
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
  panel: {
    borderTopWidth: 0.5,
    borderTopLeftRadius: radius.card,
    borderTopRightRadius: radius.card,
    paddingTop: space.md,
    paddingHorizontal: space.md,
    maxHeight: '70%',
  },
  search: {
    borderWidth: 0.5,
    borderRadius: radius.input,
    paddingHorizontal: space.md,
    paddingVertical: 10,
    marginBottom: space.sm,
  },
  list: { flexShrink: 1 },
  item: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    paddingVertical: space.md,
    borderBottomWidth: StyleSheet.hairlineWidth,
    borderBottomColor: 'transparent',
  },
});
