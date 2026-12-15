/**
 * 带一个她回来（角色创建）。
 *
 * 结构按微信「发起群聊 / 添加朋友」的层级来：先是你正在做的事（说说她是谁 →
 * 让她出来 → 改她的设定 → 保存），下面才是「也可以这样开始」的两条别的路。
 * 没有三 Tab 平铺，也没有抽屉；点开哪条路，就在当前页里往下展开那条路的表单，
 * 再点一次收起。三条路共用同一份 CharacterDraft 出口。
 *
 * - 主路（AI 对话）：描述 → `POST /characters/preview` 真打模型出草稿 → 可改 → 保存。
 * - 聊天记录复刻：选/粘导出的聊天记录（支持微信导出的 JSON 结构）→ `cloneUpload`
 *   提炼语气 → 保存时 `putCharacterStyle` 落风格。UI 上不出现平台名，只说「聊天记录」。
 * - 导入角色卡：选/粘 chara_card_v2 → `importCharacter` 直接进角色页。
 */

import React, { useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { useNavigation } from '@react-navigation/native';
import { Ionicons } from '@expo/vector-icons';
import * as DocumentPicker from 'expo-document-picker';
import { File } from 'expo-file-system';

import {
  cloneUpload,
  createCharacter,
  importCharacter,
  previewCharacter,
  putCharacterStyle,
} from '../../api/appApi';
import { AppBar, PrimaryButton, Screen } from '../../components/ui';
import { useApp } from '../../store/appStore';
import type { CharacterDraft, StyleProfile } from '../../shared/contracts';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space, touch } from '../../theme/tokens';
import PreviewCard from './PreviewCard';

/** 展开的是哪条「别的路」；null = 只走主路 */
type ExtraPath = 'clone' | 'import' | null;

const ANCHOR_SUGGESTIONS = ['温柔', '黏人', '独立', '爱笑', '安静', '直率', '体贴', '活泼'];

interface CloneDistill {
  message_count: number;
  avg_chars: number;
  max_chars: number;
  punctuation_rate: number;
  emoji_rate: number;
  particles: string[];
  catchphrases: string[];
  samples: string[];
}

interface CloneResult {
  draft: CharacterDraft;
  style: Partial<StyleProfile>;
  distill: CloneDistill;
  saved: boolean;
}

function parseMessages(raw: string): unknown[] {
  const text = raw.trim();
  if (!text) throw new Error('先选或粘一段聊天记录');
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    throw new Error('JSON 格式不对，核对一下');
  }
  if (Array.isArray(parsed)) return parsed;
  if (parsed && typeof parsed === 'object') {
    const obj = parsed as Record<string, unknown>;
    const list = obj.messages ?? obj.items ?? obj.data;
    if (Array.isArray(list)) return list;
  }
  throw new Error('没找到消息列表');
}

function splitList(text: string): string[] {
  return text
    .split(/[\n、，,]/)
    .map((s) => s.trim())
    .filter(Boolean);
}

/** 选一个本地文件并读成文本（.json / .txt）；用户取消返回 null。 */
async function pickJsonText(): Promise<{ text: string; name: string } | null> {
  const res = await DocumentPicker.getDocumentAsync({
    type: ['application/json', 'text/plain', '*/*'],
    copyToCacheDirectory: true,
    multiple: false,
  });
  if (res.canceled || !res.assets?.length) return null;
  const asset = res.assets[0];
  const webFile = (asset as unknown as { file?: { text: () => Promise<string> } }).file;
  const text = webFile?.text ? await webFile.text() : await new File(asset.uri).text();
  return { text, name: asset.name || '' };
}

export default function CharacterScreen() {
  const navigation = useNavigation();
  const refresh = useApp((s) => s.refresh);
  const { theme, type } = useTheme();

  const [path, setPath] = useState<ExtraPath>(null);

  // ── 主路：说说她是谁 ────────────────────────────────────────────────
  const [aiName, setAiName] = useState('');
  const [aiDesc, setAiDesc] = useState('');
  const [aiRel, setAiRel] = useState('');
  const [aiPersonality, setAiPersonality] = useState('');
  const [aiStyle, setAiStyle] = useState('');
  const [aiAnchors, setAiAnchors] = useState<string[]>([]);
  const [aiAnchorInput, setAiAnchorInput] = useState('');
  const [aiDialogues, setAiDialogues] = useState('');
  const [aiSaving, setAiSaving] = useState(false);
  const [aiTurns, setAiTurns] = useState<Array<{ role: 'user' | 'her'; text: string }>>([]);
  const [aiBusy, setAiBusy] = useState(false);

  // ── 聊天记录复刻 ────────────────────────────────────────────────────
  const [cloneName, setCloneName] = useState('');
  const [cloneRaw, setCloneRaw] = useState('');
  const [cloneBusy, setCloneBusy] = useState(false);
  const [cloneResult, setCloneResult] = useState<CloneResult | null>(null);
  const [cloneSaving, setCloneSaving] = useState(false);
  const [cloneFileName, setCloneFileName] = useState('');

  // ── 导入角色卡 ──────────────────────────────────────────────────────
  const [importRaw, setImportRaw] = useState('');
  const [importBusy, setImportBusy] = useState(false);
  const [importFileName, setImportFileName] = useState('');

  const aiPrompts = splitList(aiDialogues);
  const hasDraft = Boolean(aiName.trim() || aiTurns.length);

  const toggleAnchor = (anchor: string) => {
    setAiAnchors((prev) => (prev.includes(anchor) ? prev.filter((a) => a !== anchor) : [...prev, anchor]));
  };

  const addCustomAnchor = () => {
    const value = aiAnchorInput.trim();
    if (!value) return;
    if (!aiAnchors.includes(value)) setAiAnchors((prev) => [...prev, value]);
    setAiAnchorInput('');
  };

  /** 选文件读文本：复刻与导入共用同一条链路，读不到就明说，不静默失败。 */
  const pickInto = async (target: 'clone' | 'import') => {
    try {
      const picked = await pickJsonText();
      if (!picked) return;
      if (target === 'clone') {
        setCloneRaw(picked.text);
        setCloneFileName(picked.name);
        if (!cloneName.trim() && picked.name) {
          setCloneName(picked.name.replace(/\.(json|txt)$/i, '').slice(0, 20));
        }
      } else {
        setImportRaw(picked.text);
        setImportFileName(picked.name);
      }
    } catch (err) {
      Alert.alert('这个文件打不开', err instanceof Error ? err.message : '换个文件试试。');
    }
  };

  /** 把一句描述交给模型，让人设草案真的产出来（而不是让用户自己填六个框）。 */
  const runPreview = async () => {
    const desc = aiDesc.trim();
    if (!desc) {
      Alert.alert('先说说她', '比如：公司楼下的咖啡师，话不多，记得我每天喝什么。');
      return;
    }
    setAiBusy(true);
    try {
      const res = await previewCharacter({ description: desc, history: aiTurns });
      const d = res.draft;
      setAiName(d.name ?? '');
      setAiRel(d.relationship ?? '');
      setAiPersonality(d.personality ?? '');
      setAiStyle(d.speaking_style ?? '');
      setAiAnchors(d.anchors ?? []);
      setAiDialogues((d.example_dialogues ?? []).join('\n'));
      setAiTurns((prev) => [...prev, { role: 'user', text: desc }, { role: 'her', text: res.reply }]);
      setAiDesc('');
    } catch (err) {
      Alert.alert('没想出来', err instanceof Error ? err.message : '再试一次。');
    } finally {
      setAiBusy(false);
    }
  };

  const saveAi = async () => {
    const name = aiName.trim();
    if (!name) {
      Alert.alert('先给她起个名字', '名字不能为空。');
      return;
    }
    const draft: CharacterDraft = {
      name,
      description: aiDesc.trim() || aiPersonality.trim(),
      relationship: aiRel.trim(),
      personality: aiPersonality.trim(),
      speaking_style: aiStyle.trim(),
      anchors: aiAnchors,
      example_dialogues: aiPrompts,
      source: 'ai-chat',
      avatar_url: '',
    };
    setAiSaving(true);
    try {
      await createCharacter(draft);
      await refresh();
      navigation.goBack();
    } catch (err) {
      Alert.alert('没建成功', err instanceof Error ? err.message : '再试一次。');
    } finally {
      setAiSaving(false);
    }
  };

  const runClone = async () => {
    let messages: unknown[];
    try {
      messages = parseMessages(cloneRaw);
    } catch (err) {
      Alert.alert('读不出来', err instanceof Error ? err.message : '核对一下 JSON');
      return;
    }
    setCloneBusy(true);
    try {
      const res = await cloneUpload({
        name: cloneName.trim() || aiName.trim() || undefined,
        messages,
      });
      setCloneResult({
        draft: res.draft,
        style: res.style,
        distill: res.distill,
        saved: res.saved,
      });
    } catch (err) {
      Alert.alert('提炼失败', err instanceof Error ? err.message : '再试一次。');
    } finally {
      setCloneBusy(false);
    }
  };

  const updateCloneDraft = (patch: Partial<CharacterDraft>) =>
    setCloneResult((prev) => (prev ? { ...prev, draft: { ...prev.draft, ...patch } } : prev));

  const saveClone = async () => {
    if (!cloneResult || cloneSaving) return;
    const draft = cloneResult.draft;
    if (!draft.name.trim()) {
      Alert.alert('先给她起个名字', '名字不能为空。');
      return;
    }
    setCloneSaving(true);
    try {
      const created = await createCharacter(draft);
      if (cloneResult.style && Object.keys(cloneResult.style).length > 0) {
        await putCharacterStyle(created.id, cloneResult.style);
      }
      await refresh();
      navigation.goBack();
    } catch (err) {
      Alert.alert('没建成功', err instanceof Error ? err.message : '再试一次。');
    } finally {
      setCloneSaving(false);
    }
  };

  const runImport = async () => {
    const text = importRaw.trim();
    if (!text) {
      Alert.alert('先选角色卡', '文件或内容不能为空。');
      return;
    }
    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(text);
    } catch {
      Alert.alert('JSON 格式不对', '核对一下再导入。');
      return;
    }
    setImportBusy(true);
    try {
      await importCharacter(parsed);
      await refresh();
      navigation.goBack();
    } catch (err) {
      Alert.alert('导入失败', err instanceof Error ? err.message : '再试一次。');
    } finally {
      setImportBusy(false);
    }
  };

  // ── 唯一主操作：按当前所在的路决定它是什么 ──────────────────────
  const primary = (() => {
    if (path === 'clone') {
      if (!cloneResult) {
        return { label: cloneBusy ? '提炼中…' : '提炼她的语气', disabled: cloneBusy, onPress: () => void runClone() };
      }
      return {
        label: cloneSaving ? '保存中…' : '就这样，带她回来',
        disabled: !cloneResult.draft.name.trim() || cloneSaving,
        onPress: () => void saveClone(),
      };
    }
    if (path === 'import') {
      return { label: importBusy ? '导入中…' : '导入这张卡', disabled: importBusy, onPress: () => void runImport() };
    }
    return {
      label: aiSaving ? '带她回来…' : '就这样，带她回来',
      disabled: !aiName.trim() || aiSaving,
      onPress: () => void saveAi(),
    };
  })();

  return (
    <Screen padded={false}>
      <AppBar title="带一个她回来" subtitle="先说说她是谁，剩下的她会自己长出来" onBack={() => navigation.goBack()} />

      <ScrollView contentContainerStyle={styles.body} showsVerticalScrollIndicator={false} keyboardShouldPersistTaps="handled">
        {/* ① 她是谁 */}
        <Text style={[styles.section, type.meta, { color: theme.text3 }]}>她是谁</Text>
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          <RowField label="名字" value={aiName} onChange={setAiName} placeholder="她叫什么" />
          <Divider />
          <RowField label="关系" value={aiRel} onChange={setAiRel} placeholder="恋人 / 老同学 / 邻居" />
          <Divider />
          <View style={styles.tallRow}>
            <Text style={[type.meta, { color: theme.text3, width: 84 }]}>她是什么样的</Text>
            <TextInput
              value={aiDesc}
              onChangeText={setAiDesc}
              placeholder="公司楼下的咖啡师，话不多，记得我每天喝什么"
              placeholderTextColor={theme.text3}
              multiline
              style={[styles.tallInput, { color: theme.text }]}
            />
          </View>
        </View>

        {aiTurns.length > 0 ? (
          <View style={[styles.talkCard, { backgroundColor: theme.surface2, borderColor: theme.line }]}>
            {aiTurns.map((turn, idx) => (
              <View
                key={`${turn.role}-${idx}`}
                style={[styles.talkRow, { justifyContent: turn.role === 'user' ? 'flex-end' : 'flex-start' }]}
              >
                <View
                  style={[
                    styles.talkBubble,
                    {
                      backgroundColor: turn.role === 'user' ? theme.her : theme.surface,
                      borderColor: turn.role === 'user' ? theme.her : theme.line,
                    },
                  ]}
                >
                  <Text style={[type.meta, { color: turn.role === 'user' ? '#FFFBF4' : theme.text, lineHeight: 20 }]}>
                    {turn.text}
                  </Text>
                </View>
              </View>
            ))}
          </View>
        ) : null}

        {/* 次要操作：描边，不是第二个实心按钮 */}
        <Pressable
          onPress={() => void runPreview()}
          disabled={aiBusy}
          accessibilityRole="button"
          style={({ pressed }) => [
            styles.outlineBtn,
            { borderColor: theme.line, backgroundColor: theme.surface, opacity: pressed || aiBusy ? 0.65 : 1 },
          ]}
        >
          {aiBusy ? <ActivityIndicator size="small" color={theme.her} /> : <Ionicons name="sparkles-outline" size={15} color={theme.her} />}
          <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>
            {aiBusy ? '她在想…' : aiTurns.length > 0 ? '照这么改' : '让她出来'}
          </Text>
        </Pressable>

        {/* ② 她的设定：模型写出来的草稿，随时改 */}
        {hasDraft ? (
          <>
            <Text style={[styles.section, type.meta, { color: theme.text3 }]}>她的设定</Text>
            <View style={styles.previewWrap}>
              <PreviewCard
                name={aiName}
                relationship={aiRel}
                status={aiPersonality || aiStyle}
                prompts={aiPrompts}
              />
            </View>
            <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
              <RowField label="关系" value={aiRel} onChange={setAiRel} placeholder="恋人 / 老同学 / 邻居" />
              <Divider />
              <View style={styles.tallRow}>
                <Text style={[type.meta, { color: theme.text3, width: 84 }]}>性格</Text>
                <TextInput
                  value={aiPersonality}
                  onChangeText={setAiPersonality}
                  placeholder="慢热、体贴、有点黏人"
                  placeholderTextColor={theme.text3}
                  multiline
                  style={[styles.tallInput, { color: theme.text }]}
                />
              </View>
              <Divider />
              <View style={styles.tallRow}>
                <Text style={[type.meta, { color: theme.text3, width: 84 }]}>语气</Text>
                <TextInput
                  value={aiStyle}
                  onChangeText={setAiStyle}
                  placeholder="句子短、爱用语气词、会主动反问"
                  placeholderTextColor={theme.text3}
                  multiline
                  style={[styles.tallInput, { color: theme.text }]}
                />
              </View>
              <Divider />
              <View style={styles.tallRow}>
                <Text style={[type.meta, { color: theme.text3, width: 84 }]}>她的口头禅</Text>
                <TextInput
                  value={aiAnchors.join('、')}
                  onChangeText={(v) => setAiAnchors(splitList(v))}
                  placeholder="顿号分隔，如：你先睡、别熬夜"
                  placeholderTextColor={theme.text3}
                  style={[styles.tallInput, { color: theme.text }]}
                />
              </View>
              <Divider />
              <View style={styles.tallRow}>
                <Text style={[type.meta, { color: theme.text3, width: 84 }]}>她会怎么说</Text>
                <TextInput
                  value={aiDialogues}
                  onChangeText={setAiDialogues}
                  placeholder={'每行一句，如：\n今天过得怎么样\n记得照顾好自己'}
                  placeholderTextColor={theme.text3}
                  multiline
                  style={[styles.tallInput, { color: theme.text, minHeight: 76 }]}
                />
              </View>
            </View>

            <View style={styles.chipRow}>
              {ANCHOR_SUGGESTIONS.map((anchor) => (
                <Pressable
                  key={anchor}
                  onPress={() => toggleAnchor(anchor)}
                  style={[
                    styles.chip,
                    {
                      backgroundColor: aiAnchors.includes(anchor) ? theme.accentSoft : theme.surface2,
                      borderColor: aiAnchors.includes(anchor) ? theme.accent : theme.line,
                    },
                  ]}
                >
                  <Text style={[type.meta, { color: aiAnchors.includes(anchor) ? theme.accent : theme.text2 }]}>
                    {anchor}
                  </Text>
                </Pressable>
              ))}
              <View style={styles.customAnchorRow}>
                <TextInput
                  value={aiAnchorInput}
                  onChangeText={setAiAnchorInput}
                  placeholder="自定义"
                  placeholderTextColor={theme.text3}
                  style={[styles.chipInput, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
                  onSubmitEditing={addCustomAnchor}
                />
                <Pressable onPress={addCustomAnchor} hitSlop={space.sm} accessibilityRole="button">
                  <Text style={[type.meta, { color: theme.her }]}>添加</Text>
                </Pressable>
              </View>
            </View>
          </>
        ) : null}

        {/* ③ 也可以这样开始：两条别的路，展开就在这一页 */}
        <Text style={[styles.section, type.meta, { color: theme.text3 }]}>也可以这样开始</Text>
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          <EntryRow
            icon="chatbubbles-outline"
            title="聊天记录复刻"
            subtitle="选一份导出的聊天记录，只学她说话的样子"
            expanded={path === 'clone'}
            onPress={() => setPath((p) => (p === 'clone' ? null : 'clone'))}
          />
          {path === 'clone' ? (
            <View style={[styles.panel, { backgroundColor: theme.surface2 }]}>
              {!cloneResult ? (
                <>
                  <Pressable
                    onPress={() => void pickInto('clone')}
                    style={[styles.pickBtn, { borderColor: theme.line, backgroundColor: theme.surface }]}
                    accessibilityRole="button"
                  >
                    <Ionicons name="document-outline" size={15} color={theme.text2} />
                    <Text style={[type.meta, { color: theme.text2 }]}>
                      {cloneFileName ? `已选：${cloneFileName}` : '从手机里选记录文件'}
                    </Text>
                  </Pressable>
                  <Text style={[type.meta, { color: theme.text3 }]}>
                    支持 .json / .txt；导出后直接选这个文件就行
                  </Text>
                  <RowField
                    label="她的名字"
                    value={cloneName}
                    onChange={setCloneName}
                    placeholder="留空就从记录里取"
                  />
                  <TextInput
                    value={cloneRaw}
                    onChangeText={setCloneRaw}
                    placeholder={'也可以直接粘：\n[\n  "今天吃了吗",\n  "早点睡，别熬太晚"\n]'}
                    placeholderTextColor={theme.text3}
                    multiline
                    style={[styles.textArea, { color: theme.text, backgroundColor: theme.surface, borderColor: theme.line }]}
                  />
                </>
              ) : (
                <>
                  <View style={styles.previewWrap}>
                    <PreviewCard
                      name={cloneResult.draft.name}
                      relationship={cloneResult.draft.relationship}
                      status={cloneResult.draft.personality || cloneResult.draft.speaking_style}
                      prompts={cloneResult.draft.example_dialogues}
                    />
                  </View>
                  <View style={styles.distillCard}>
                    <DistillRow label="消息条数" value={String(cloneResult.distill.message_count)} />
                    <DistillRow label="平均句长" value={`${cloneResult.distill.avg_chars} 字`} />
                    <DistillRow label="最长一句" value={`${cloneResult.distill.max_chars} 字`} />
                    <DistillRow label="标点率" value={cloneResult.distill.punctuation_rate.toFixed(2)} />
                    <DistillRow label="表情率" value={cloneResult.distill.emoji_rate.toFixed(2)} />
                    <DistillRow label="语气词" value={cloneResult.distill.particles.join('、') || '无'} />
                    <DistillRow label="口头禅" value={cloneResult.distill.catchphrases.join('、') || '无'} />
                  </View>
                  {cloneResult.distill.samples.length > 0 ? (
                    <View style={styles.distillCard}>
                      <Text style={[type.meta, { color: theme.text3 }]}>她的原话</Text>
                      {cloneResult.distill.samples.slice(0, 8).map((sample, idx) => (
                        <Text key={idx} style={[styles.sampleLine, type.meta, { color: theme.text2 }]}>
                          · {sample}
                        </Text>
                      ))}
                    </View>
                  ) : null}
                  <RowField
                    label="名字"
                    value={cloneResult.draft.name}
                    onChange={(v) => updateCloneDraft({ name: v })}
                  />
                  <RowField
                    label="关系"
                    value={cloneResult.draft.relationship}
                    onChange={(v) => updateCloneDraft({ relationship: v })}
                    placeholder="恋人 / 老同学"
                  />
                  <Pressable
                    onPress={() => setCloneResult(null)}
                    hitSlop={space.sm}
                    accessibilityRole="button"
                  >
                    <Text style={[type.meta, { color: theme.text2 }]}>换一份记录再提炼</Text>
                  </Pressable>
                </>
              )}
            </View>
          ) : null}

          <Divider />

          <EntryRow
            icon="document-text-outline"
            title="导入角色卡"
            subtitle="chara_card_v2 或任意角色 JSON"
            expanded={path === 'import'}
            onPress={() => setPath((p) => (p === 'import' ? null : 'import'))}
          />
          {path === 'import' ? (
            <View style={[styles.panel, { backgroundColor: theme.surface2 }]}>
              <Pressable
                onPress={() => void pickInto('import')}
                style={[styles.pickBtn, { borderColor: theme.line, backgroundColor: theme.surface }]}
                accessibilityRole="button"
              >
                <Ionicons name="document-outline" size={15} color={theme.text2} />
                <Text style={[type.meta, { color: theme.text2 }]}>
                  {importFileName ? `已选：${importFileName}` : '从手机里选角色卡'}
                </Text>
              </Pressable>
              <Text style={[type.meta, { color: theme.text3 }]}>
                支持 chara_card_v2 / .json；粘进来也行
              </Text>
              <TextInput
                value={importRaw}
                onChangeText={setImportRaw}
                placeholder={'或者直接粘：\n{\n  "name": "她",\n  "description": "…"\n}'}
                placeholderTextColor={theme.text3}
                multiline
                style={[styles.textArea, { color: theme.text, backgroundColor: theme.surface, borderColor: theme.line }]}
              />
            </View>
          ) : null}
        </View>

        {/* 唯一主操作 */}
        <View style={styles.primaryWrap}>
          <PrimaryButton label={primary.label} disabled={primary.disabled} onPress={primary.onPress} />
        </View>
      </ScrollView>
    </Screen>
  );
}

/** 微信式单行输入：左标签右输入，行高 ≥44，不画输入框边框。 */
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
      <Text style={[type.body, { color: theme.text3, fontSize: 15 }]}>{label}</Text>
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

/** 微信「添加朋友」式入口行：图标 + 标题 + 一句副标题 + chevron。 */
function EntryRow({
  icon,
  title,
  subtitle,
  expanded,
  onPress,
}: {
  icon: keyof typeof Ionicons.glyphMap;
  title: string;
  subtitle: string;
  expanded: boolean;
  onPress: () => void;
}) {
  const { theme, type } = useTheme();
  return (
    <Pressable
      onPress={onPress}
      accessibilityRole="button"
      accessibilityState={{ expanded }}
      style={({ pressed }) => [
        styles.entryRow,
        { backgroundColor: pressed ? theme.surface2 : 'transparent' },
      ]}
    >
      <View style={[styles.entryIcon, { backgroundColor: theme.accentSoft, borderColor: theme.line }]}>
        <Ionicons name={icon} size={17} color={theme.accent} />
      </View>
      <View style={{ flex: 1 }}>
        <Text style={[type.body, { color: theme.text, fontSize: 16 }]}>{title}</Text>
        <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]} numberOfLines={1}>
          {subtitle}
        </Text>
      </View>
      <Ionicons
        name={expanded ? 'chevron-down' : 'chevron-forward'}
        size={16}
        color={theme.text3}
      />
    </Pressable>
  );
}

function Divider() {
  const { theme } = useTheme();
  return <View style={[styles.divider, { backgroundColor: theme.line }]} />;
}

function DistillRow({ label, value }: { label: string; value: string }) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.distillRow}>
      <Text style={[type.meta, { color: theme.text3, width: 76 }]}>{label}</Text>
      <Text style={[type.body, { color: theme.text, flex: 1 }]} numberOfLines={2}>
        {value || '—'}
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  body: { paddingBottom: 132, paddingHorizontal: space.lg },
  section: { marginTop: space.xl, marginBottom: space.sm, marginLeft: space.xs, letterSpacing: 0.4 },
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
  tallInput: { flex: 1, fontSize: 15, lineHeight: 21, minHeight: 64, paddingVertical: 0, textAlignVertical: 'top' },
  divider: { height: StyleSheet.hairlineWidth, marginLeft: space.lg },
  previewWrap: { alignItems: 'center', paddingVertical: space.md },
  talkCard: {
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    padding: space.md,
    gap: 8,
    marginTop: space.md,
  },
  talkRow: { flexDirection: 'row' },
  talkBubble: {
    maxWidth: '86%',
    borderRadius: radius.bubble,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 12,
    paddingVertical: 8,
  },
  outlineBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: space.sm,
    height: touch.min,
    borderRadius: radius.button,
    borderWidth: StyleSheet.hairlineWidth,
    marginTop: space.md,
  },
  entryRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    minHeight: 60,
    paddingHorizontal: space.lg,
    paddingVertical: space.md,
  },
  entryIcon: {
    width: 34,
    height: 34,
    borderRadius: 9,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  panel: { padding: space.lg, gap: space.md },
  pickBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 6,
    paddingHorizontal: space.md,
    height: touch.min,
    borderRadius: radius.button,
    borderWidth: StyleSheet.hairlineWidth,
  },
  textArea: {
    minHeight: 110,
    borderRadius: radius.input,
    borderWidth: StyleSheet.hairlineWidth,
    padding: space.md,
    fontSize: 14,
    textAlignVertical: 'top',
  },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm, marginTop: space.md },
  chip: {
    paddingHorizontal: space.md,
    height: 32,
    borderRadius: radius.button,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  chipInput: {
    flex: 1,
    height: 36,
    borderRadius: radius.input,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: space.md,
    fontSize: 14,
  },
  customAnchorRow: { flexDirection: 'row', alignItems: 'center', gap: space.md, width: '100%' },
  distillCard: { gap: space.sm },
  distillRow: { flexDirection: 'row', alignItems: 'flex-start', gap: space.md },
  sampleLine: { lineHeight: 20, paddingVertical: 2 },
  primaryWrap: { marginTop: space.xl },
});