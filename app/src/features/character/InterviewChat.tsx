/**
 * 「引路人对话式造人」主编排。
 *
 * 分工：
 *  - 对话只负责采集：每条消息真实调 POST /characters/interview，draft 以服务端返回合并；
 *  - ready=true 后点「生成她的设定」走现有 previewCharacter → 可编辑设定卡 →
 *    createCharacter（复刻记录再补 putCharacterStyle）落库；不做纯对话直接落库；
 *  - `+` 面板复用现有聊天记录复刻（cloneUpload）与角色卡导入（importCharacter）链路。
 */

import React, { useEffect, useRef, useState } from 'react';
import {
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
import { Ionicons } from '@expo/vector-icons';
import { useNavigation } from '@react-navigation/native';

import {
  cloneUpload,
  createCharacter,
  importCharacter,
  postCharacterInterview,
  previewCharacter,
  putCharacterStyle,
} from '../../api/appApi';
import { AppBar, PrimaryButton, Screen } from '../../components/ui';
import { useApp } from '../../store/appStore';
import type {
  CharacterDraft,
  InterviewDraft,
  InterviewTurn,
  StyleProfile,
} from '../../shared/contracts';
import { useTheme } from '../../theme/ThemeProvider';
import { cover, radius, space, touch } from '../../theme/tokens';
import { ActionSheet } from '../messages/ActionSheet';
import { ChatBubble } from './ChatBubble';
import { CharacterLiveCard } from './CharacterLiveCard';
import { SettingEditor } from './SettingEditor';
import {
  EMPTY_INTERVIEW_DRAFT,
  GUIDE_WELCOME,
  GUIDE_WELCOME_HINT,
  RELATION_CHIPS,
  characterDraftFromInterview,
  historyFromMessages,
  interviewDraftFromClone,
  mergeInterviewDraft,
  turnsFromMessages,
} from './interviewModel';
import type { InterviewMessage } from './interviewModel';
import { parseMessages, pickJsonText } from './importUtils';

const MAX_TURNS = 20;

let seq = 0;
const uid = () => `msg-${Date.now()}-${(seq += 1)}`;

export default function InterviewChat() {
  const navigation = useNavigation();
  const refresh = useApp((s) => s.refresh);
  const { theme, type } = useTheme();

  const [messages, setMessages] = useState<InterviewMessage[]>(() => [
    { id: 'guide-welcome', role: 'guide', text: GUIDE_WELCOME, ts: Date.now() },
    { id: 'guide-hint', role: 'guide', text: GUIDE_WELCOME_HINT, ts: Date.now() },
  ]);
  const [draft, setDraft] = useState<InterviewDraft>(EMPTY_INTERVIEW_DRAFT);
  const [busy, setBusy] = useState(false);
  const [ready, setReady] = useState(false);
  const [summary, setSummary] = useState<string | null>(null);
  const [editorOpen, setEditorOpen] = useState(false);
  const [editorDraft, setEditorDraft] = useState<CharacterDraft | null>(null);
  const [cloneStyle, setCloneStyle] = useState<Partial<StyleProfile> | null>(null);
  const [sheetOpen, setSheetOpen] = useState(false);
  const [input, setInput] = useState('');
  const [saving, setSaving] = useState(false);
  const [cardCollapsed, setCardCollapsed] = useState(false);

  const messagesRef = useRef(messages);
  const scrollRef = useRef<React.ComponentRef<typeof ScrollView> | null>(null);
  const inputRef = useRef<React.ComponentRef<typeof TextInput> | null>(null);
  const pendingTextRef = useRef('');

  const appendMsg = (msg: InterviewMessage) => {
    messagesRef.current = [...messagesRef.current, msg];
    setMessages(messagesRef.current);
  };

  // 新消息 / 忙碌态 / 面板开合时贴到底部
  useEffect(() => {
    const t = setTimeout(() => scrollRef.current?.scrollToEnd({ animated: false }), 60);
    return () => clearTimeout(t);
  }, [messages, busy, ready, editorOpen]);

  /** 调 interview：draft 以服务端返回为准合并；失败保留输入并给可重试入口。 */
  const runInterview = async (turns: InterviewTurn[], baseDraft?: InterviewDraft) => {
    setBusy(true);
    try {
      const res = await postCharacterInterview({ turns, draft: baseDraft ?? draft });
      setDraft((prev) => mergeInterviewDraft(prev, res.draft));
      appendMsg({ id: uid(), role: 'guide', text: res.reply, ts: Date.now() });
      setReady(res.ready);
      setSummary(res.summary);
    } catch (err) {
      const message = err instanceof Error ? err.message : '连不上服务器，再试一次。';
      appendMsg({ id: uid(), role: 'system', text: message, ts: Date.now() });
      setInput(pendingTextRef.current);
    } finally {
      setBusy(false);
    }
  };

  const sendText = (raw: string) => {
    const text = raw.trim();
    if (!text || busy || editorOpen) return;
    pendingTextRef.current = text;
    const userMsg: InterviewMessage = { id: uid(), role: 'user', text, ts: Date.now() };
    appendMsg(userMsg);
    setInput('');
    const turns = turnsFromMessages(messagesRef.current).slice(-MAX_TURNS);
    void runInterview(turns);
  };

  const retryLast = () => {
    if (pendingTextRef.current) sendText(pendingTextRef.current);
  };

  /** 信息够了：走现有 previewCharacter 出可编辑草稿，不直接落库。 */
  const onGenerate = async () => {
    if (busy || editorOpen) return;
    setBusy(true);
    try {
      const description = draft.description || summary || draft.personality || '';
      const history = historyFromMessages(messagesRef.current);
      const res = await previewCharacter({ description, history });
      const base = characterDraftFromInterview(draft);
      const merged: CharacterDraft = {
        ...base,
        ...res.draft,
        anchors: res.draft.anchors?.length ? res.draft.anchors : base.anchors,
        example_dialogues: res.draft.example_dialogues?.length
          ? res.draft.example_dialogues
          : base.example_dialogues,
      };
      setEditorDraft(merged);
      setEditorOpen(true);
    } catch (err) {
      Alert.alert('没想出来', err instanceof Error ? err.message : '再试一次。');
    } finally {
      setBusy(false);
    }
  };

  /** 确认设定卡：现有 createCharacter 落库；复刻记录再补 putCharacterStyle。 */
  const onConfirmEditor = async (edited: CharacterDraft) => {
    if (!edited.name.trim()) return;
    setSaving(true);
    try {
      const created = await createCharacter(edited);
      if (cloneStyle && Object.keys(cloneStyle).length > 0) {
        await putCharacterStyle(created.id, cloneStyle);
      }
      await refresh();
      navigation.goBack();
    } catch (err) {
      Alert.alert('没建成功', err instanceof Error ? err.message : '再试一次。');
    } finally {
      setSaving(false);
    }
  };

  const onBackToChat = () => {
    setEditorOpen(false);
    setReady(false);
    inputRef.current?.focus();
  };

  /** 导入聊天记录：复用 cloneUpload（不落库），提炼结果进对话再触发 interview。 */
  const onImportClone = async () => {
    try {
      const picked = await pickJsonText();
      if (!picked) return;
      const parsedMessages = parseMessages(picked.text);
      setBusy(true);
      const res = await cloneUpload({ name: draft.name.trim() || undefined, messages: parsedMessages });
      const nextDraft = mergeInterviewDraft(draft, interviewDraftFromClone(res.draft));
      setDraft(nextDraft);
      setCloneStyle(res.style);
      const feedback = buildCloneFeedback(res.distill);
      appendMsg({ id: uid(), role: 'guide', text: feedback, ts: Date.now() });
      const note = `（已导入 ${res.distill.message_count} 条聊天记录：${res.distill.samples
        .slice(0, 3)
        .join('、')}）`;
      appendMsg({ id: uid(), role: 'user', text: note, ts: Date.now() });
      const turns = turnsFromMessages(messagesRef.current).slice(-MAX_TURNS);
      await runInterview(turns, nextDraft);
    } catch (err) {
      Alert.alert('读不出来', err instanceof Error ? err.message : '核对一下文件');
    } finally {
      setBusy(false);
    }
  };

  /** 导入角色卡：复用现有 importCharacter 落库链路，成功后刷新返回消息页。 */
  const onImportCard = async () => {
    try {
      const picked = await pickJsonText();
      if (!picked) return;
      let parsed: Record<string, unknown>;
      try {
        parsed = JSON.parse(picked.text);
      } catch {
        Alert.alert('JSON 格式不对', '核对一下再导入。');
        return;
      }
      setBusy(true);
      await importCharacter(parsed);
      await refresh();
      navigation.goBack();
    } catch (err) {
      Alert.alert('导入失败', err instanceof Error ? err.message : '再试一次。');
    } finally {
      setBusy(false);
    }
  };

  const showChips = messages.length <= 2;

  return (
    <Screen padded={false}>
      <AppBar
        title="带一个她回来"
        subtitle="先聊几句，她会慢慢长出来"
        onBack={() => navigation.goBack()}
        right={
          <Pressable
            onPress={() => navigation.goBack()}
            hitSlop={space.sm}
            accessibilityRole="button"
            style={styles.skip}
          >
            <Text style={[type.meta, { color: theme.text3 }]}>先这样</Text>
          </Pressable>
        }
      />

      <KeyboardAvoidingView
        style={styles.flex}
        behavior={Platform.OS === 'ios' ? 'padding' : 'height'}
        keyboardVerticalOffset={Platform.OS === 'ios' ? 0 : 80}
      >
        <CharacterLiveCard draft={draft} collapsed={cardCollapsed} onToggle={() => setCardCollapsed((c) => !c)} />

        <ScrollView
          ref={scrollRef}
          style={styles.flex}
          contentContainerStyle={styles.listContent}
          keyboardShouldPersistTaps="handled"
          showsVerticalScrollIndicator={false}
        >
          {messages.map((msg) => (
            <ChatBubble
              key={msg.id}
              side={msg.role}
              text={msg.text}
              ts={msg.ts}
              showName={msg.role === 'guide'}
              status={msg.role === 'system' ? 'failed' : undefined}
              onRetry={msg.role === 'system' ? retryLast : undefined}
            />
          ))}

          {busy && !editorOpen ? (
            <ChatBubble side="guide" text="" ts={Date.now()} status="typing" showName />
          ) : null}

          {showChips && !editorOpen ? (
            <View style={styles.chipRow}>
              {RELATION_CHIPS.map((chip) => (
                <Pressable
                  key={chip}
                  onPress={() => sendText(chip)}
                  disabled={busy}
                  accessibilityRole="button"
                  style={[styles.chip, { backgroundColor: theme.surface2, borderColor: theme.line }]}
                >
                  <Text style={[type.meta, { color: theme.text2 }]}>{chip}</Text>
                </Pressable>
              ))}
            </View>
          ) : null}

          {ready && !editorOpen ? (
            <View style={styles.summaryBlock}>
              {summary ? (
                <ChatBubble side="guide" text={summary} ts={Date.now()} showName />
              ) : null}
              <PrimaryButton
                label="生成她的设定"
                disabled={busy}
                onPress={() => void onGenerate()}
              />
              <Pressable onPress={onBackToChat} hitSlop={space.sm} accessibilityRole="button">
                <Text style={[type.meta, { color: theme.text2, textAlign: 'center' }]}>再聊聊</Text>
              </Pressable>
            </View>
          ) : null}

          {editorOpen && editorDraft ? (
            <SettingEditor
              draft={editorDraft}
              saving={saving}
              onConfirm={onConfirmEditor}
              onCancel={onBackToChat}
            />
          ) : null}
        </ScrollView>

        <View style={[styles.bar, { backgroundColor: cover.barVellum, borderTopColor: theme.line }]}>
          <View style={styles.row}>
            <Pressable
              onPress={() => setSheetOpen(true)}
              disabled={busy}
              hitSlop={6}
              accessibilityRole="button"
              accessibilityLabel="更多操作"
              style={[styles.plus, { opacity: busy ? 0.4 : 1 }]}
            >
              <Ionicons name="add-circle-outline" size={29} color={theme.text} />
            </Pressable>

            <View
              style={[
                styles.inputWrap,
                { backgroundColor: cover.vellumLift, borderColor: theme.line },
              ]}
            >
              <TextInput
                ref={inputRef}
                value={input}
                onChangeText={setInput}
                placeholder="跟引路人说说她…"
                placeholderTextColor={theme.text3}
                editable={!busy}
                multiline
                style={[styles.input, { color: theme.text }]}
                onSubmitEditing={() => sendText(input)}
              />
            </View>

            <Pressable
              onPress={() => sendText(input)}
              disabled={busy || !input.trim()}
              hitSlop={6}
              accessibilityRole="button"
              accessibilityLabel="发送"
              style={[
                styles.send,
                {
                  backgroundColor: theme.accentSoft,
                  borderColor: theme.accent,
                  opacity: busy || !input.trim() ? 0.4 : 1,
                },
              ]}
            >
              <Text style={[styles.sendText, { color: theme.accent }]}>发送</Text>
            </Pressable>
          </View>
        </View>
      </KeyboardAvoidingView>

      <ActionSheet
        visible={sheetOpen}
        title="也可以这样开始"
        actions={[
          { label: '导入聊天记录', onPress: () => void onImportClone() },
          { label: '导入角色卡', onPress: () => void onImportCard() },
        ]}
        onClose={() => setSheetOpen(false)}
      />
    </Screen>
  );
}

/** 由复刻提炼结果拼一句引路人反馈：语气 + 还差什么。 */
function buildCloneFeedback(distill: {
  message_count: number;
  avg_chars: number;
  particles: string[];
  catchphrases: string[];
}): string {
  const parts = [`平均每句 ${distill.avg_chars} 字`];
  if (distill.particles.length) parts.push(`语气词 ${distill.particles.join('、')}`);
  if (distill.catchphrases.length) parts.push(`口头禅 ${distill.catchphrases.join('、')}`);
  return `我从记录里读到她的语气是：${parts.join('，')}。还差名字 / 关系，跟我说说。`;
}

const styles = StyleSheet.create({
  flex: { flex: 1 },
  listContent: { paddingBottom: 132, paddingTop: space.sm, gap: space.sm },
  skip: { minWidth: touch.min, height: touch.min, alignItems: 'flex-end', justifyContent: 'center' },
  bar: { borderTopWidth: StyleSheet.hairlineWidth, paddingHorizontal: 6, paddingTop: 7, paddingBottom: 7 },
  row: { flexDirection: 'row', alignItems: 'flex-end', gap: 6, minHeight: 44 },
  plus: {
    width: touch.min,
    height: touch.min,
    borderRadius: touch.min / 2,
    alignItems: 'center',
    justifyContent: 'center',
  },
  inputWrap: {
    flex: 1,
    borderRadius: radius.input,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 10,
    paddingVertical: 8,
    justifyContent: 'center',
    maxHeight: 120,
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
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm, paddingHorizontal: space.md, marginTop: space.sm },
  chip: {
    paddingHorizontal: space.md,
    height: 32,
    borderRadius: radius.button,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  summaryBlock: { gap: space.sm, paddingHorizontal: space.md, paddingTop: space.md },
});
