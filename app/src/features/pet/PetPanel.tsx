/**
 * 桌宠设置面板（世界页入口弹出层）。
 *
 * 面板内实时预览 App 内桌宠：开关、状态循环、收起 / 展开。
 * 系统级跨应用悬浮窗（OVERLAY）不在本波实现，可行性评估见交付报告 D。
 */

import React from 'react';
import { Modal, Pressable, StyleSheet, Switch, Text, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

import { PetOverlay } from './PetOverlay';
import { usePetStore } from './petStore';
import { PET_MOOD_LABEL } from './petLogic';

interface PetPanelProps {
  visible: boolean;
  onClose: () => void;
  cid: string;
  name: string;
}

export function PetPanel({ visible, onClose, cid, name }: PetPanelProps) {
  const { theme, type } = useTheme();
  const prefs = usePetStore((s) => s.prefs);
  const setEnabled = usePetStore((s) => s.setEnabled);
  const setMinimized = usePetStore((s) => s.setMinimized);
  const cycleMood = usePetStore((s) => s.cycleMood);

  return (
    <Modal visible={visible} animationType="fade" transparent onRequestClose={onClose}>
      <View style={[styles.backdrop, { backgroundColor: theme.overlay }]}>
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          <View style={styles.head}>
            <View>
              <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>桌面宠物</Text>
              <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>
                让她以小形象留在页面旁边
              </Text>
            </View>
            <Pressable
              onPress={onClose}
              accessibilityRole="button"
              accessibilityLabel="关闭桌宠面板"
              hitSlop={space.sm}
            >
              <Ionicons name="close" size={20} color={theme.text2} />
            </Pressable>
          </View>

          {/* 预览舞台：桌宠在面板内的实时位置与状态 */}
          <View style={[styles.stage, { backgroundColor: theme.surface2, borderColor: theme.line }]}>
            {prefs.enabled ? (
              <PetOverlay characterId={cid} name={name} preview />
            ) : (
              <Text style={[type.meta, { color: theme.text3 }]}>开启后，她会出现在这里</Text>
            )}
          </View>

          <View style={styles.row}>
            <View style={styles.rowText}>
              <Text style={[type.body, { color: theme.text }]}>开启桌宠</Text>
              <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>
                在 App 内悬浮，可拖动、可互动
              </Text>
            </View>
            <Switch
              value={prefs.enabled}
              onValueChange={setEnabled}
              trackColor={{ true: theme.accent, false: theme.line }}
              thumbColor={theme.surface}
            />
          </View>

          {prefs.enabled ? (
            <>
              <View style={styles.row}>
                <View style={styles.rowText}>
                  <Text style={[type.body, { color: theme.text }]}>当前状态</Text>
                  <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>
                    {PET_MOOD_LABEL[prefs.mood]}
                    {prefs.line ? ` · ${prefs.line}` : ''}
                  </Text>
                </View>
                <Pressable
                  onPress={cycleMood}
                  accessibilityRole="button"
                  accessibilityLabel="切换桌宠状态"
                  style={[styles.btn, { borderColor: theme.accent, backgroundColor: theme.accentSoft }]}
                >
                  <Text style={[type.meta, { color: theme.accent }]}>切换</Text>
                </Pressable>
              </View>

              <View style={styles.row}>
                <View style={styles.rowText}>
                  <Text style={[type.body, { color: theme.text }]}>收起形态</Text>
                  <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>
                    {prefs.minimized ? '已收起为小图标，轻点可展开' : '收起后只留一个小图标'}
                  </Text>
                </View>
                <Pressable
                  onPress={() => setMinimized(!prefs.minimized)}
                  accessibilityRole="button"
                  accessibilityLabel={prefs.minimized ? '展开桌宠' : '收起桌宠'}
                  style={[styles.btn, { borderColor: theme.line, backgroundColor: theme.surface2 }]}
                >
                  <Text style={[type.meta, { color: theme.text2 }]}>{prefs.minimized ? '展开' : '收起'}</Text>
                </Pressable>
              </View>
            </>
          ) : null}

          <Text style={[styles.note, type.meta, { color: theme.text3 }]}>
            桌宠在 App 内悬浮，可拖动、轻点互动。跨应用的系统桌面悬浮窗为原生能力，当前版本未实现。
          </Text>
        </View>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: space.xl },
  card: {
    width: '100%',
    maxWidth: 360,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    padding: space.lg,
    gap: space.md,
  },
  head: { flexDirection: 'row', alignItems: 'flex-start', justifyContent: 'space-between' },
  stage: {
    height: 170,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
    overflow: 'hidden',
  },
  row: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: space.md },
  rowText: { flex: 1 },
  btn: { height: 36, paddingHorizontal: space.lg, borderRadius: radius.button, borderWidth: StyleSheet.hairlineWidth, alignItems: 'center', justifyContent: 'center' },
  note: { lineHeight: 18 },
});

export default PetPanel;
