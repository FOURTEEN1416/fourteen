/**
 * 桌宠设置面板（世界页入口弹出层）。
 *
 * 面板内实时预览 App 内桌宠：开关、状态循环、收起 / 展开。面板打开期间，
 * 全局悬浮实例避让，只保留面板内舞台预览，避免同屏双实例。
 * Android 额外提供「显示在手机桌面」系统悬浮窗开关：先查悬浮窗权限，
 * 无权限跳系统设置，有权限启动原生悬浮窗；原生 × 关闭后，面板打开时回读清除标志位，
 * 把 `systemOverlay` 开关同步回 false。
 */

import React, { useEffect, useState } from 'react';
import { Modal, Platform, Pressable, StyleSheet, Switch, Text, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { hairline, radius, rowH, shadow, space, touch } from '../../theme/tokens';
import { useTheme } from '../../theme/ThemeProvider';

import { PetOverlay } from './PetOverlay';
import { PET_STATE_LABEL, resolveCharacterKey } from './petLogic';
import { usePetStore } from './petStore';
import {
  consumeOverlayClosedFlag,
  hasSystemOverlayPermission,
  requestSystemOverlayPermission,
  startSystemOverlay,
  stopSystemOverlay,
} from './petOverlayNative';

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
  const cycleState = usePetStore((s) => s.cycleState);
  const setSystemOverlay = usePetStore((s) => s.setSystemOverlay);
  const setPanelOpen = usePetStore((s) => s.setPanelOpen);
  const [permHint, setPermHint] = useState(false);

  // 面板打开期间隐藏全局悬浮实例，只留面板内预览；卸载 / 关闭时复位。
  useEffect(() => {
    if (!visible) {
      setPanelOpen(false);
      return;
    }
    setPanelOpen(true);
    // 原生悬浮窗被 × 关闭后，这里回读清除标志位，把开关同步回 false。
    void consumeOverlayClosedFlag().then((closed) => {
      if (closed) setSystemOverlay(false);
    });
    return () => setPanelOpen(false);
  }, [visible, setPanelOpen, setSystemOverlay]);

  const charKey = resolveCharacterKey(cid, name);
  const android = Platform.OS === 'android';

  const toggleOverlay = async (v: boolean) => {
    if (!android) return;
    if (v) {
      const granted = await hasSystemOverlayPermission();
      if (!granted) {
        setPermHint(true);
        requestSystemOverlayPermission();
        return;
      }
      setPermHint(false);
      const ok = await startSystemOverlay({ character: charKey, state: prefs.state, text: prefs.line });
      setSystemOverlay(ok);
      return;
    }
    setPermHint(false);
    await stopSystemOverlay();
    setSystemOverlay(false);
  };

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
              <View style={styles.empty}>
                <Ionicons name="paw-outline" size={22} color={theme.text3} />
                <Text style={[type.meta, { color: theme.text3, marginTop: space.xs }]}>
                  开启后，她会出现在这里
                </Text>
              </View>
            )}
          </View>

          <View style={[styles.row, styles.rowDivider, { borderBottomColor: theme.line }]}>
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
              thumbColor={theme.switchThumb}
            />
          </View>

          {prefs.enabled ? (
            <>
              <View style={[styles.row, styles.rowDivider, { borderBottomColor: theme.line }]}>
                <View style={styles.rowText}>
                  <Text style={[type.body, { color: theme.text }]}>当前状态</Text>
                  <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>
                    {PET_STATE_LABEL[prefs.state]}
                    {prefs.line ? ` · ${prefs.line}` : ''}
                  </Text>
                </View>
                <Pressable
                  onPress={cycleState}
                  accessibilityRole="button"
                  accessibilityLabel="切换桌宠状态"
                  style={[styles.btn, { borderColor: theme.accent, backgroundColor: theme.accentSoft }]}
                >
                  <Text style={[type.meta, { color: theme.accent }]}>切换</Text>
                </Pressable>
              </View>

              <View style={[styles.row, styles.rowDivider, { borderBottomColor: theme.line }]}>
                <View style={styles.rowText}>
                  <Text style={[type.body, { color: theme.text }]}>收起形态</Text>
                  <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>
                    {prefs.minimized ? '已收起为小立绘，轻点可展开' : '收起后只留一个小立绘'}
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

          {android ? (
            <View style={[styles.row, !prefs.enabled ? { ...styles.rowDivider, borderBottomColor: theme.line } : null]}>
              <View style={styles.rowText}>
                <Text style={[type.body, { color: theme.text }]}>显示在手机桌面</Text>
                <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>
                  {permHint ? '已跳转到权限设置，授权后回到这里再次开启' : '挂到系统桌面，离开 App 也能看到她'}
                </Text>
              </View>
              <Switch
                value={prefs.systemOverlay}
                onValueChange={toggleOverlay}
                trackColor={{ true: theme.accent, false: theme.line }}
                thumbColor={theme.switchThumb}
              />
            </View>
          ) : null}

          <Text style={[styles.note, type.meta, { color: theme.text3 }]}>
            系统桌面悬浮窗已支持（需要悬浮窗权限）。App 内悬浮可拖动、轻点互动；双击进入聊天，长按打开菜单。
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
    borderWidth: hairline.width,
    padding: space.lg,
    gap: space.md,
    ...shadow('card'),
  },
  head: { flexDirection: 'row', alignItems: 'flex-start', justifyContent: 'space-between' },
  stage: {
    height: 170,
    borderRadius: radius.card,
    borderWidth: hairline.width,
    alignItems: 'center',
    justifyContent: 'center',
    overflow: 'hidden',
  },
  empty: { alignItems: 'center', justifyContent: 'center', padding: space.lg },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: space.md,
    minHeight: rowH.setting,
    paddingVertical: space.sm,
  },
  rowDivider: { borderBottomWidth: hairline.width },
  rowText: { flex: 1 },
  btn: {
    minHeight: touch.min,
    paddingHorizontal: space.lg,
    borderRadius: radius.button,
    borderWidth: hairline.width,
    alignItems: 'center',
    justifyContent: 'center',
  },
  note: { lineHeight: 18, marginTop: space.xs },
});

export default PetPanel;
