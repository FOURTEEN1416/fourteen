/**
 * 统一输入栏（单聊 / 多人共用）。
 *
 * - 文本输入 + 加号面板入口 + 发送键；麦克风为占位入口，本轮不接语音；
 * - 有引用时输入框上方出现引用条：「回复 谁：摘要」+ 关闭；
 * - 草稿：未发送内容存模块级 Map，key 由 draftKey（一般传会话 id）给出，切走再回来回填。
 */

import React, { useEffect, useRef } from 'react';
import {
  Platform,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { useTheme } from '../../theme/ThemeProvider';
import { cover, radius, rowH, space, touch } from '../../theme/tokens';

/** 模块级草稿表：key = draftKey，value = 未发送文本。 */
const drafts = new Map<string, string>();

const MAX_LINES = 5;
const LINE_HEIGHT = 22;
const INPUT_VERTICAL_PAD = 8;
const MAX_INPUT_HEIGHT = MAX_LINES * LINE_HEIGHT + INPUT_VERTICAL_PAD * 2;

export interface ReplyDraft {
  name: string;
  snippet: string;
}

export interface ComposerProps {
  value: string;
  onChange: (text: string) => void;
  onSend: () => void;
  onPlus: () => void;
  reply: ReplyDraft | null;
  onClearReply: () => void;
  disabled?: boolean;
  placeholder?: string;
  sending?: boolean;
  draftKey?: string;
  hidePlus?: boolean;
}

interface WebKeyEvent {
  key?: string;
  shiftKey?: boolean;
  preventDefault: () => void;
}

export function Composer({
  value,
  onChange,
  onSend,
  onPlus,
  reply,
  onClearReply,
  disabled,
  placeholder,
  sending,
  draftKey,
  hidePlus,
}: ComposerProps) {
  const { theme } = useTheme();
  const restoredRef = useRef(false);

  const canSend = value.trim().length > 0 && !disabled && !sending;
  const lineCount = Math.max(
    1,
    Math.min(MAX_LINES, value.split('\n').length + Math.floor(value.length / 24)),
  );
  const inputHeight = 40 + (lineCount - 1) * LINE_HEIGHT;

  // 回来时回填草稿：仅在挂载后执行一次。
  useEffect(() => {
    if (!draftKey || restoredRef.current) return;
    const saved = drafts.get(draftKey);
    if (saved != null) {
      restoredRef.current = true;
      onChange(saved);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draftKey]);

  const handleChange = (text: string) => {
    if (draftKey) drafts.set(draftKey, text);
    onChange(text);
  };

  const handleSend = () => {
    if (!canSend) return;
    if (draftKey) drafts.delete(draftKey);
    onChange('');
    onSend();
  };

  // Web/桌面：Enter 发送，Shift+Enter 换行；原生端走多行输入与发送键。
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const handleKeyDown = (e: any) => {
    const event = e as WebKeyEvent;
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      handleSend();
    }
  };

  return (
    <View
      style={[
        styles.bar,
        {
          // 1.4.5 输入条＝一条半透明纸带（与顶栏呼应），输入框是更亮的硫酸纸片；墨色夜间仍用实底
          backgroundColor: theme.name === 'ink' ? theme.bg : cover.barVellum,
          borderTopColor: theme.line,
        },
      ]}
    >
      {reply ? (
        <View style={[styles.replyBar, { borderColor: theme.line, backgroundColor: theme.surface2 }]}>
          <View style={styles.replyBody}>
            <Text style={[styles.replyLabel, { color: theme.her }]} numberOfLines={1}>
              回复 {reply.name}
            </Text>
            <Text style={[styles.replySnippet, { color: theme.text2 }]} numberOfLines={1}>
              {reply.snippet}
            </Text>
          </View>
          <Pressable
            onPress={onClearReply}
            hitSlop={8}
            accessibilityRole="button"
            accessibilityLabel="取消引用"
            style={styles.replyClose}
          >
            <Ionicons name="close" size={16} color={theme.text3} />
          </Pressable>
        </View>
      ) : null}

      <View style={styles.row}>
        {hidePlus ? null : (
          <Pressable
            onPress={onPlus}
            disabled={disabled}
            hitSlop={6}
            accessibilityRole="button"
            accessibilityLabel="更多操作"
            style={({ pressed }) => [
              styles.plus,
              { opacity: disabled ? 0.4 : pressed ? 0.7 : 1 },
            ]}
          >
            <Ionicons name="add-circle-outline" size={29} color={theme.text} />
          </Pressable>
        )}

        <View
          style={[
            styles.inputWrap,
            {
              backgroundColor: theme.name === 'ink' ? theme.surface : cover.vellumLift,
              borderColor: theme.line,
              maxHeight: MAX_INPUT_HEIGHT,
              height: inputHeight,
            },
          ]}
        >
          <TextInput
            value={value}
            onChangeText={handleChange}
            placeholder={placeholder ?? ''}
            placeholderTextColor={theme.text3}
            editable={!disabled}
            multiline
            numberOfLines={1}
            textAlignVertical="center"
            style={[
              styles.input,
              { color: theme.text, lineHeight: LINE_HEIGHT },
              Platform.OS === 'web'
                ? ({ outlineStyle: 'none', scrollbarWidth: 'none' } as unknown as object)
                : null,
            ]}
            {...(Platform.OS === 'web' ? { onKeyDown: handleKeyDown } : null)}
          />
        </View>

        {/* 微信式：没输入时右侧是语音/更多占位，有输入才出现「发送」；纸间皮肤＝淡彩纸片 + 青石墨边 + 青石墨字 */}
        {canSend ? (
          <Pressable
            onPress={handleSend}
            hitSlop={6}
            accessibilityRole="button"
            accessibilityLabel="发送"
            style={({ pressed }) => [
              styles.send,
              {
                backgroundColor: pressed ? theme.bubbleMeAlt : theme.accentSoft,
                borderColor: theme.accent,
                opacity: pressed ? 0.9 : 1,
              },
            ]}
          >
            <Text style={[styles.sendText, { color: theme.accent }]}>发送</Text>
          </Pressable>
        ) : (
          <Pressable
            disabled
            accessibilityRole="button"
            accessibilityLabel="语音（暂未开放）"
            style={[styles.plus, { opacity: 0.6 }]}
          >
            <Ionicons name="mic-outline" size={24} color={theme.text2} />
          </Pressable>
        )}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  bar: {
    borderTopWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 6,
    paddingTop: 7,
    paddingBottom: 7,
  },
  row: { flexDirection: 'row', alignItems: 'flex-end', gap: 6, minHeight: 44 },
  replyBar: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    borderWidth: StyleSheet.hairlineWidth,
    borderRadius: radius.input,
    paddingHorizontal: space.md,
    paddingVertical: space.sm2,
    marginBottom: space.sm,
  },
  replyBody: { flex: 1, minWidth: 0, gap: 2 },
  replyLabel: { fontSize: 12, fontWeight: '600' },
  replySnippet: { fontSize: 12.5 },
  replyClose: { width: touch.min, height: touch.min, alignItems: 'center', justifyContent: 'center' },
  plus: {
    width: touch.min,
    height: touch.min,
    borderRadius: touch.min / 2,
    alignItems: 'center',
    justifyContent: 'center',
  },
  inputWrap: {
    flex: 1,
    borderRadius: 4,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 10,
    paddingVertical: INPUT_VERTICAL_PAD,
    justifyContent: 'center',
  },
  input: { fontSize: 16, padding: 0 },
  send: {
    height: 36,
    minWidth: 54,
    borderRadius: 4,
    borderWidth: 1,
    paddingHorizontal: 12,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 2,
  },
  sendText: { fontSize: 15, fontWeight: '600' },
});
