/**
 * 角色资产屏（1.8.0，P1-9）：角色卡导出、预设模板创建、语音克隆入口、训练状态与数据集入口。
 *
 * 路由：/cast/:cid/assets（路径注册由主控完成）。
 * 所有动作有真实回执：loading / 成功 / 失败；后端 message 直出，不吞异常。
 * 后端暂不支持的能力以明确只读状态展示，不放假输入框 / 假按钮。
 *
 * 语料口径：克隆 / 数据集从该角色最近聊天历史配对「用户一句 → 她的回复一句」；
 * 配不成一轮时按钮禁用并给出原因，不向后端发空请求（空对话后端 422）。
 */

import React, { useEffect, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Pressable,
  Share,
  StyleSheet,
  Text,
  View,
} from 'react-native';

import {
  cloneVoice,
  createFromTemplate,
  exportCharacterCard,
  fetchThread,
  getTraining,
  listTemplates,
  postTrainingDatasets,
  type CardExportResult,
  type CharacterTemplate,
  type TrainingStatus,
} from '../../api/characterApi';
import { AppBar, Screen } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space, touch } from '../../theme/tokens';
import {
  canSubmitCorpus,
  conversationsToBody,
  exportDisabled,
  pairConversations,
  type ConversationPair,
} from './personaModel';

interface AssetsScreenProps {
  cid: string;
  onBack: () => void;
  /** 模板创建成功后回调新角色 id（由主控导航到新角色资料 / 聊天）。 */
  onCreated?: (newCid: string) => void;
}

const CORPUS_TURNS = 60;

export function AssetsScreen({ cid, onBack, onCreated }: AssetsScreenProps) {
  const { theme, type } = useTheme();

  // 角色卡导出
  const [exporting, setExporting] = useState(false);
  const [exportResult, setExportResult] = useState<CardExportResult | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);

  // 预设模板
  const [templatesLoading, setTemplatesLoading] = useState(true);
  const [templates, setTemplates] = useState<CharacterTemplate[]>([]);
  const [templatesError, setTemplatesError] = useState<string | null>(null);
  const [creatingId, setCreatingId] = useState<string | null>(null);

  // 克隆 / 数据集语料
  const [corpusLoading, setCorpusLoading] = useState(true);
  const [corpusError, setCorpusError] = useState<string | null>(null);
  const [pairs, setPairs] = useState<ConversationPair[]>([]);
  const [cloning, setCloning] = useState(false);
  const [cloneMessage, setCloneMessage] = useState<string | null>(null);
  const [cloneError, setCloneError] = useState<string | null>(null);
  const [datasetBusy, setDatasetBusy] = useState(false);
  const [datasetMessage, setDatasetMessage] = useState<string | null>(null);

  // 训练状态
  const [trainingLoading, setTrainingLoading] = useState(true);
  const [training, setTraining] = useState<TrainingStatus | null>(null);
  const [trainingError, setTrainingError] = useState<string | null>(null);

  const canSubmit = canSubmitCorpus(pairs);

  useEffect(() => {
    let alive = true;
    setTrainingLoading(true);
    setTrainingError(null);
    getTraining(cid)
      .then((status) => {
        if (alive) setTraining(status);
      })
      .catch((err) => {
        if (alive) setTrainingError(err instanceof Error ? err.message : '训练状态暂时读不到');
      })
      .finally(() => {
        if (alive) setTrainingLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [cid]);

  useEffect(() => {
    let alive = true;
    setTemplatesLoading(true);
    setTemplatesError(null);
    listTemplates()
      .then((res) => {
        if (alive) setTemplates(res.items);
      })
      .catch((err) => {
        if (alive) setTemplatesError(err instanceof Error ? err.message : '预设模板暂时读不到');
      })
      .finally(() => {
        if (alive) setTemplatesLoading(false);
      });
  }, [cid]);

  useEffect(() => {
    let alive = true;
    setCorpusLoading(true);
    setCorpusError(null);
    fetchThread(cid, CORPUS_TURNS)
      .then((messages) => {
        if (alive) setPairs(pairConversations(messages, CORPUS_TURNS));
      })
      .catch((err) => {
        if (alive) setCorpusError(err instanceof Error ? err.message : '聊天记录暂时读不到');
      })
      .finally(() => {
        if (alive) setCorpusLoading(false);
      });
  }, [cid]);

  const onExport = async () => {
    setExporting(true);
    setExportError(null);
    try {
      const result = await exportCharacterCard(cid);
      setExportResult(result);
    } catch (err) {
      setExportError(err instanceof Error ? err.message : '导出没成功');
    } finally {
      setExporting(false);
    }
  };

  const shareExport = async () => {
    if (!exportResult) return;
    const content = exportResult.card ? JSON.stringify(exportResult.card, null, 2) : '';
    if (!content) return;
    try {
      await Share.share({ message: content });
    } catch {
      /* 用户取消或系统不可用，不打断流程 */
    }
  };

  const onUseTemplate = async (tpl: CharacterTemplate) => {
    if (creatingId) return;
    setCreatingId(String(tpl.id));
    try {
      const created = await createFromTemplate(String(tpl.id));
      if (created.id) onCreated?.(created.id);
    } catch (err) {
      Alert.alert('没创建成', err instanceof Error ? err.message : '再试一次。');
    } finally {
      setCreatingId(null);
    }
  };

  const onClone = async () => {
    if (cloning || !canSubmit) return;
    setCloning(true);
    setCloneError(null);
    setCloneMessage(null);
    try {
      const res = await cloneVoice(cid, { conversations: conversationsToBody(pairs) });
      const sample = res.sample_count != null ? `样本 ${res.sample_count} 条` : '已受理';
      setCloneMessage(res.person_id ? `${sample} · 编号 ${res.person_id}` : sample);
    } catch (err) {
      setCloneError(err instanceof Error ? err.message : '克隆没发起');
    } finally {
      setCloning(false);
    }
  };

  const onUploadDatasets = async () => {
    if (datasetBusy || !canSubmit) return;
    setDatasetBusy(true);
    setDatasetMessage(null);
    try {
      const res = await postTrainingDatasets(cid, { conversations: conversationsToBody(pairs) });
      const sample = res.sample_count != null ? `样本 ${res.sample_count} 条` : '已登记';
      setDatasetMessage(res.person_id ? `${sample} · 编号 ${res.person_id}` : sample);
    } catch (err) {
      Alert.alert('数据集没上传', err instanceof Error ? err.message : '再试一次。');
    } finally {
      setDatasetBusy(false);
    }
  };

  const corpusHint = corpusLoading
    ? '正在读取聊天记录…'
    : corpusError
      ? corpusError
      : canSubmit
        ? `已取 ${pairs.length} 轮对话 · 可提交`
        : '对话还不够，再聊几句后再来';

  return (
    <Screen padded={false}>
      <AppBar title="角色资产" onBack={onBack} />

      <View style={styles.body}>
        {/* 角色卡导出 */}
        <SectionLabel text="角色卡" />
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          <Text style={[type.meta, { color: theme.text2 }]}>
            把她的设定导出成角色卡，分享给别人导入。
          </Text>
          <Pressable
            onPress={() => void onExport()}
            disabled={exportDisabled(exporting)}
            accessibilityRole="button"
          >
            <View
              style={[
                styles.actionBtn,
                {
                  backgroundColor: theme.accentSoft,
                  borderWidth: 1,
                  borderColor: theme.accent,
                  opacity: exporting ? 0.5 : 1,
                },
              ]}
            >
              {exporting ? (
                <ActivityIndicator size="small" color={theme.accent} />
              ) : (
                <Text style={[styles.actionBtnText, { color: theme.text }]}>导出角色卡</Text>
              )}
            </View>
          </Pressable>

          {exportError ? (
            <Text style={[type.meta, { color: theme.danger }]}>{exportError}</Text>
          ) : null}

          {exportResult ? (
            <View style={styles.resultBlock}>
              <View style={styles.fileRow}>
                <Text style={[type.meta, { color: theme.text2 }]} numberOfLines={1}>
                  {exportResult.filename}
                </Text>
                <Text style={[type.meta, { color: theme.text3, fontSize: 11 }]}>
                  {exportResult.format}
                  {typeof exportResult.size === 'number' ? ` · ${exportResult.size} B` : ''}
                </Text>
              </View>
              {exportResult.card ? (
                <Text style={[type.meta, { color: theme.text2 }]} numberOfLines={6}>
                  {JSON.stringify(exportResult.card, null, 2)}
                </Text>
              ) : null}
              {exportResult.card ? (
                <Pressable onPress={() => void shareExport()} accessibilityRole="button">
                  <Text style={[type.meta, { color: theme.accent }]}>分享这张卡</Text>
                </Pressable>
              ) : null}
            </View>
          ) : null}
        </View>

        {/* 预设模板 */}
        <SectionLabel text="预设模板" />
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          {templatesLoading ? (
            <ActivityIndicator size="small" color={theme.accent} />
          ) : templatesError ? (
            <Text style={[type.meta, { color: theme.danger }]}>{templatesError}</Text>
          ) : templates.length === 0 ? (
            <Text style={[type.meta, { color: theme.text3 }]}>当前版本没有预设模板</Text>
          ) : (
            templates.map((tpl) => {
              const busy = creatingId === String(tpl.id);
              return (
                <View key={String(tpl.id)} style={styles.templateRow}>
                  <View style={{ flex: 1 }}>
                    <Text style={[type.body, { color: theme.text, fontSize: 16 }]} numberOfLines={1}>
                      {tpl.name}
                    </Text>
                    {tpl.description ? (
                      <Text style={[type.meta, { color: theme.text3 }]} numberOfLines={2}>
                        {tpl.description}
                      </Text>
                    ) : null}
                  </View>
                  <Pressable
                    onPress={() => void onUseTemplate(tpl)}
                    disabled={busy || Boolean(creatingId)}
                    accessibilityRole="button"
                    style={styles.actionBtn}
                  >
                    {busy ? (
                      <ActivityIndicator size="small" color={theme.accent} />
                    ) : (
                      <Text style={[type.meta, { color: theme.accent }]}>用这个创建</Text>
                    )}
                  </Pressable>
                </View>
              );
            })
          )}
        </View>

        {/* 语音克隆 */}
        <SectionLabel text="语音克隆" />
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          <Text style={[type.meta, { color: theme.text2 }]}>
            用她留下的语料克隆一条属于她的声音。
          </Text>
          <Text
            style={[
              type.meta,
              { color: corpusError ? theme.danger : canSubmit ? theme.success : theme.text3 },
            ]}
          >
            {corpusHint}
          </Text>
          <Pressable
            onPress={() => void onClone()}
            disabled={cloning || !canSubmit}
            accessibilityRole="button"
          >
            <View
              style={[
                styles.actionBtn,
                {
                  backgroundColor: theme.accentSoft,
                  borderWidth: 1,
                  borderColor: theme.accent,
                  opacity: cloning || !canSubmit ? 0.5 : 1,
                },
              ]}
            >
              {cloning ? (
                <ActivityIndicator size="small" color={theme.accent} />
              ) : (
                <Text style={[styles.actionBtnText, { color: theme.text }]}>开始克隆她的声音</Text>
              )}
            </View>
          </Pressable>
          {cloneMessage ? (
            <Text style={[type.meta, { color: theme.success }]}>{cloneMessage}</Text>
          ) : null}
          {cloneError ? (
            <Text style={[type.meta, { color: theme.danger }]}>{cloneError}</Text>
          ) : null}
        </View>

        {/* 训练状态与数据集 */}
        <SectionLabel text="训练" />
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          {trainingLoading ? (
            <ActivityIndicator size="small" color={theme.accent} />
          ) : trainingError ? (
            <View>
              <Text style={[type.meta, { color: theme.text3 }]}>当前版本不支持查看训练状态</Text>
              <Text style={[type.meta, { color: theme.danger, marginTop: space.xs }]}>{trainingError}</Text>
            </View>
          ) : training ? (
            <>
              <View style={styles.trainingRow}>
                <Text style={[type.body, { color: theme.text }]}>管线</Text>
                <Text style={[type.meta, { color: training.available ? theme.success : theme.danger }]}>
                  {training.available ? '就绪' : '不可用'}
                </Text>
              </View>
              {training.description ? (
                <Text style={[type.meta, { color: theme.text2 }]}>{training.description}</Text>
              ) : null}
              {training.steps.length > 0 ? (
                <Text style={[type.meta, { color: theme.text3 }]}>
                  步骤：{training.steps.join('、')}
                </Text>
              ) : null}
              {Object.keys(training.state).length > 0 ? (
                <Text style={[type.meta, { color: theme.text3 }]} numberOfLines={4}>
                  {JSON.stringify(training.state)}
                </Text>
              ) : null}
              <Text
                style={[
                  type.meta,
                  { color: corpusError ? theme.danger : canSubmit ? theme.success : theme.text3 },
                ]}
              >
                {corpusHint}
              </Text>
              <Pressable
                onPress={() => void onUploadDatasets()}
                disabled={datasetBusy || !canSubmit}
                accessibilityRole="button"
              >
                <View
                  style={[
                    styles.actionBtn,
                    {
                      borderWidth: 1,
                      borderColor: theme.line,
                      opacity: datasetBusy || !canSubmit ? 0.5 : 1,
                    },
                  ]}
                >
                  {datasetBusy ? (
                    <ActivityIndicator size="small" color={theme.accent} />
                  ) : (
                    <Text style={[type.meta, { color: theme.text }]}>上传训练语料数据集</Text>
                  )}
                </View>
              </Pressable>
              {datasetMessage ? (
                <Text style={[type.meta, { color: theme.success }]}>{datasetMessage}</Text>
              ) : null}
            </>
          ) : null}
        </View>
      </View>
    </Screen>
  );
}

function SectionLabel({ text }: { text: string }) {
  const { theme, type } = useTheme();
  return <Text style={[styles.section, type.meta, { color: theme.text3 }]}>{text}</Text>;
}

const styles = StyleSheet.create({
  body: { paddingHorizontal: space.lg, paddingBottom: space.huge, gap: space.sm },
  section: { marginTop: space.xl, marginBottom: space.sm, letterSpacing: 0.6 },
  card: {
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    padding: space.lg,
    gap: space.md,
  },
  templateRow: { flexDirection: 'row', alignItems: 'center', gap: space.md },
  trainingRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  resultBlock: { gap: space.sm },
  fileRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: space.sm },
  actionBtn: {
    minHeight: touch.min,
    borderRadius: radius.button,
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: space.md,
  },
  actionBtnText: { fontSize: 15, fontWeight: '600' },
});
