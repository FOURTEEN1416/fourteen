/**
 * 能力面板：只列真实能跑通的模块。
 *
 * 目前只放两个：
 * - 打个电话：走客户端通话页；
 * - 记一笔：调用服务端 /modules/actions/{id}/run，真正写入长期记忆，
 *   并往当前会话补一条她的回执（服务端已落库）。
 *
 * 提醒、打开应用等模块在能力没有真正闭环前不在这里出现，避免「有字段没做到」。
 */

import React, { useEffect, useState } from 'react';
import {
  ActivityIndicator,
  Modal,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { getModules, runModule, type AppModule, type ModuleRunResult } from '../../api/appApi';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';
import { runtimeLocationLabel } from '../../lib/runtimeLocation';
import { useSheetBottomPad } from '../../lib/useSheetInset';

const SUPPORTED = new Set(['call', 'note']);

export function CapabilitySheet({
  visible,
  cid,
  onClose,
  onCall,
  onResult,
}: {
  visible: boolean;
  cid: string;
  onClose: () => void;
  onCall: () => void;
  onResult: (result: ModuleRunResult) => void;
}) {
  const { theme, type } = useTheme();
  const [modules, setModules] = useState<AppModule[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [step, setStep] = useState<'list' | 'note'>('list');
  const [note, setNote] = useState('');
  const [running, setRunning] = useState(false);
  const [runError, setRunError] = useState<string | null>(null);
  const bottomPad = useSheetBottomPad();

  useEffect(() => {
    if (!visible) return;
    setStep('list');
    setNote('');
    setRunError(null);
    setLoading(true);
    setLoadError(null);
    getModules()
      .then((res) => setModules(res.items.filter((item) => SUPPORTED.has(item.id))))
      .catch((err: unknown) =>
        setLoadError(err instanceof Error ? err.message : '能力暂时没连上'),
      )
      .finally(() => setLoading(false));
  }, [visible]);

  const submitNote = async () => {
    const text = note.trim();
    if (!text || running) return;
    setRunning(true);
    setRunError(null);
    try {
      const result = await runModule(`a_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`, {
        module_id: 'note',
        character_id: cid,
        arg: text,
      });
      onResult(result);
      onClose();
    } catch (err) {
      setRunError(err instanceof Error ? err.message : '这条没记下来，再试一次');
    } finally {
      setRunning(false);
    }
  };

  const pick = (module: AppModule) => {
    if (module.id === 'call') {
      onClose();
      onCall();
      return;
    }
    if (module.id === 'note') {
      setStep('note');
      return;
    }
  };

  return (
    <Modal transparent visible={visible} animationType="fade" onRequestClose={onClose}>
      <Pressable style={[styles.backdrop, { backgroundColor: theme.overlay }]} onPress={onClose}>
        <Pressable
          style={[styles.sheet, { backgroundColor: theme.surface, borderColor: theme.line, paddingBottom: bottomPad }]}
          onPress={() => undefined}
        >
          {step === 'note' ? (
            <>
              <View style={styles.head}>
                <Pressable
                  onPress={() => setStep('list')}
                  hitSlop={space.sm}
                  style={styles.back}
                  accessibilityRole="button"
                  accessibilityLabel="返回"
                >
                  <Ionicons name="chevron-back" size={18} color={theme.text2} />
                </Pressable>
                <Text style={[type.title, { color: theme.text, fontSize: 18 }]}>记一笔</Text>
                <View style={styles.back} />
              </View>
              <Text style={[type.meta, { color: theme.text2, marginTop: 4 }]}>
                她会记进长期记忆，下次聊天能想起来。
              </Text>
              <TextInput
                value={note}
                onChangeText={(text) => {
                  setNote(text);
                  setRunError(null);
                }}
                placeholder="比如：我对芒果过敏。"
                placeholderTextColor={theme.text3}
                multiline
                autoFocus
                maxLength={500}
                style={[
                  styles.input,
                  { color: theme.text, borderColor: theme.line, backgroundColor: theme.surface2 },
                ]}
              />
              {runError ? (
                <Text style={[type.meta, { color: theme.danger, marginTop: 8 }]}>{runError}</Text>
              ) : null}
              <Pressable
                onPress={() => void submitNote()}
                disabled={!note.trim() || running}
                accessibilityRole="button"
                accessibilityState={{ disabled: !note.trim() || running }}
              >
                <View
                  style={[
                    styles.primary,
                    {
                      backgroundColor: theme.her,
                      opacity: note.trim() && !running ? 1 : 0.35,
                    },
                  ]}
                >
                  {running ? (
                    <ActivityIndicator color={theme.onHer} size="small" />
                  ) : (
                    <Text style={[styles.primaryText, { color: theme.onHer }]}>让她记住</Text>
                  )}
                </View>
              </Pressable>
            </>
          ) : (
            <>
              <Text style={[type.title, { color: theme.text, fontSize: 18 }]}>她能替你做的</Text>
              <Text style={[type.meta, { color: theme.text2, marginTop: 4 }]}>
                现在真的能替你做的，就这些。
              </Text>

              {loading ? (
                <View style={styles.center}>
                  <ActivityIndicator color={theme.her} />
                </View>
              ) : loadError ? (
                <Text style={[type.meta, { color: theme.danger, marginTop: space.lg }]}>
                  {loadError}
                </Text>
              ) : (
                <ScrollView style={{ marginTop: space.md }} showsVerticalScrollIndicator={false}>
                  {modules.map((module) => {
                    const location = runtimeLocationLabel(module);
                    return (
                      <Pressable
                        key={module.id}
                        onPress={() => pick(module)}
                        accessibilityRole="button"
                        accessibilityLabel={
                          module.id === 'call'
                            ? `打个电话${location ? `，${location}` : ''}`
                            : `记一笔${location ? `，${location}` : ''}`
                        }
                        style={({ pressed }) => [
                          styles.row,
                          {
                            backgroundColor: pressed ? theme.surface2 : 'transparent',
                            borderColor: theme.line,
                          },
                        ]}
                      >
                        <View style={[styles.iconWrap, { backgroundColor: theme.surface2 }]}>
                          <Ionicons
                            name={module.id === 'call' ? 'call-outline' : 'bookmark-outline'}
                            size={18}
                            color={theme.her}
                          />
                        </View>
                        <View style={{ flex: 1, minWidth: 0 }}>
                          <Text style={[type.body, { color: theme.text, fontSize: 16 }]}>
                            {module.id === 'call' ? '打个电话' : '记一笔'}
                          </Text>
                          <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>
                            {module.id === 'call'
                              ? '现在就听见她的声音'
                              : '把你说过的小事记在心里'}
                          </Text>
                          {location ? (
                            <View
                              style={[
                                styles.runtimeChip,
                                { backgroundColor: theme.surface2, borderColor: theme.line },
                              ]}
                            >
                              <Text style={[type.meta, { color: theme.text3 }]}>{location}</Text>
                            </View>
                          ) : null}
                        </View>
                        <Ionicons name="chevron-forward" size={15} color={theme.text3} />
                      </Pressable>
                    );
                  })}
                  {modules.length === 0 ? (
                    <Text style={[type.meta, { color: theme.text3, marginTop: space.lg }]}>
                      这会儿没有能用的能力。
                    </Text>
                  ) : null}
                  <Text style={[type.meta, { color: theme.text3, marginTop: space.lg, lineHeight: 20 }]}>
                    她还在学怎么在手机上替你做事。等她真的会了，再放进来。
                  </Text>
                </ScrollView>
              )}
            </>
          )}
        </Pressable>
      </Pressable>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: { flex: 1, justifyContent: 'flex-end' },
  sheet: {
    borderTopLeftRadius: radius.card,
    borderTopRightRadius: radius.card,
    borderTopWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: space.xl,
    paddingTop: space.lg,
    maxHeight: '72%',
  },
  head: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  back: { width: 24, height: 24, alignItems: 'center', justifyContent: 'center' },
  input: {
    minHeight: 96,
    maxHeight: 160,
    borderRadius: radius.input ?? 8,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 12,
    paddingTop: 10,
    paddingBottom: 10,
    marginTop: space.md,
    fontSize: 15,
    lineHeight: 22,
    textAlignVertical: 'top',
  },
  primary: {
    height: 46,
    borderRadius: radius.button,
    alignItems: 'center',
    justifyContent: 'center',
    marginTop: space.lg,
  },
  runtimeChip: {
    alignSelf: 'flex-start',
    marginTop: space.xs,
    paddingHorizontal: space.sm,
    height: 24,
    borderRadius: radius.button,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  primaryText: { fontSize: 15, fontWeight: '600' },
  center: { paddingVertical: space.xl, alignItems: 'center' },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    paddingVertical: 14,
    borderBottomWidth: StyleSheet.hairlineWidth,
  },
  iconWrap: {
    width: 36,
    height: 36,
    borderRadius: 10,
    alignItems: 'center',
    justifyContent: 'center',
  },
});