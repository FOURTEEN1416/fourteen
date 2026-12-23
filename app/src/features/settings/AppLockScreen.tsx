/**
 * 应用锁设置屏（1.8.0）：开启 / 修改 PIN / 关闭，生物识别优先、失败回退 PIN。
 *
 * 状态机：
 * - idle：按当前开关状态展示动作（未开启 → 开启；已开启 → 修改 PIN / 关闭）。
 * - setup：设置新 PIN（两次输入一致 → setupPin）。
 * - verify：改 PIN / 关闭前先验明身份（原 PIN 或生物识别；生物识别失败不绕开）。
 * - change：身份验证通过后设置新 PIN。
 *
 * 锁开关与 PIN 落 expo-secure-store；本屏不直接渲染锁屏（LockGate 负责）。
 */

import React, { useCallback, useState } from 'react';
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
import { useFocusEffect } from '@react-navigation/native';

import {
  authenticateBiometric,
  biometricAvailable,
  disableLock,
  isLockEnabled,
  sanitizePinInput,
  setupPin,
  validatePinPair,
  verifyPin,
} from '../../lib/appLock';
import { AppBar, Screen } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

type Stage = 'idle' | 'setup' | 'verify' | 'change';
type VerifyPurpose = 'change' | 'disable';

export default function AppLockScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const [stage, setStage] = useState<Stage>('idle');
  const [purpose, setPurpose] = useState<VerifyPurpose>('change');
  const [enabled, setEnabled] = useState(false);
  const [biometric, setBiometric] = useState(false);
  const [busy, setBusy] = useState(false);
  const [oldPin, setOldPin] = useState('');
  const [pinA, setPinA] = useState('');
  const [pinB, setPinB] = useState('');

  /** 回前台 / 回到本页时刷新开关状态与生物识别能力。 */
  const refresh = useCallback(async () => {
    const [lock, bio] = await Promise.all([isLockEnabled(), biometricAvailable()]);
    setEnabled(lock);
    setBiometric(bio);
  }, []);

  useFocusEffect(
    useCallback(() => {
      void refresh();
    }, [refresh]),
  );

  const resetInputs = () => {
    setOldPin('');
    setPinA('');
    setPinB('');
  };

  const enterSetup = () => {
    resetInputs();
    setStage('setup');
  };

  const enterVerify = (next: VerifyPurpose) => {
    setPurpose(next);
    resetInputs();
    setStage('verify');
  };

  /** 身份验证通过后：关闭直接落库；改 PIN 进入新 PIN 输入步。 */
  const proceedAfterVerify = async () => {
    if (purpose === 'disable') {
      setBusy(true);
      try {
        await disableLock();
        await refresh();
        Alert.alert('应用锁已关闭');
        setStage('idle');
      } finally {
        setBusy(false);
      }
      return;
    }
    resetInputs();
    setStage('change');
  };

  const onBiometric = async () => {
    const res = await authenticateBiometric();
    if (res.status === 'success') {
      await proceedAfterVerify();
      return;
    }
    if (res.status === 'unavailable') {
      Alert.alert('本机暂不支持生物识别', '请用 PIN 验证身份');
    } else {
      Alert.alert('生物识别未通过', '请用 PIN 验证身份');
    }
  };

  const submitVerify = async () => {
    const ok = await verifyPin(oldPin);
    if (!ok) {
      Alert.alert('原 PIN 不对，再试一次');
      setOldPin('');
      return;
    }
    await proceedAfterVerify();
  };

  const submitSetup = async () => {
    const cleanA = sanitizePinInput(pinA);
    const cleanB = sanitizePinInput(pinB);
    const pair = validatePinPair(cleanA, cleanB);
    if (!pair.ok) {
      Alert.alert(
        pair.reason === 'format' ? '请输入 6 位数字 PIN' : '两次输入不一致，请再确认一次',
      );
      return;
    }
    setBusy(true);
    try {
      const ok = await setupPin(cleanA);
      if (!ok) {
        Alert.alert('开启失败，请重试');
        return;
      }
      await refresh();
      Alert.alert(
        '应用锁已开启',
        biometric ? '下次进入会优先使用指纹/人脸，失败可回退 PIN' : undefined,
      );
      setStage('idle');
    } finally {
      setBusy(false);
    }
  };

  const submitChange = async () => {
    const cleanA = sanitizePinInput(pinA);
    const cleanB = sanitizePinInput(pinB);
    const pair = validatePinPair(cleanA, cleanB);
    if (!pair.ok) {
      Alert.alert(
        pair.reason === 'format' ? '请输入 6 位数字 PIN' : '两次输入不一致，请再确认一次',
      );
      return;
    }
    setBusy(true);
    try {
      const ok = await setupPin(cleanA);
      if (!ok) {
        Alert.alert('修改失败，请重试');
        return;
      }
      await refresh();
      Alert.alert('PIN 已修改');
      setStage('idle');
    } finally {
      setBusy(false);
    }
  };

  const confirmDisable = () => {
    Alert.alert('关闭应用锁', '关闭后进入 App 不再需要验证。', [
      { text: '再想想', style: 'cancel' },
      { text: '关闭', style: 'destructive', onPress: () => enterVerify('disable') },
    ]);
  };

  return (
    <Screen padded={false}>
      <AppBar title="应用锁" onBack={onBack} />
      <KeyboardAvoidingView
        behavior={Platform.OS === 'ios' ? 'padding' : undefined}
        style={{ flex: 1 }}
      >
        <ScrollView
          contentContainerStyle={styles.body}
          keyboardShouldPersistTaps="handled"
          showsVerticalScrollIndicator={false}
        >
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <View style={styles.statusRow}>
              <Text style={[type.meta, { color: theme.text2 }]}>应用锁</Text>
              <Text
                style={[type.body, { color: enabled ? theme.success : theme.text2, fontWeight: '600' }]}
              >
                {enabled ? '已开启' : '未开启'}
              </Text>
            </View>
            <Divider />
            <View style={[styles.statusRow, { alignItems: 'flex-start' }]}>
              <Text style={[type.meta, { color: theme.text2 }]}>生物识别</Text>
              <Text
                style={[type.meta, { color: biometric ? theme.text2 : theme.text3, textAlign: 'right', flex: 1 }]}
              >
                {biometric
                  ? '指纹 / 人脸可用'
                  : '本机不支持或未录入生物识别，开启后仅用 PIN 解锁'}
              </Text>
            </View>
          </View>

          {stage === 'idle' ? (
            <View style={styles.actionCard}>
              {enabled ? (
                <>
                  <Pressable
                    onPress={() => enterVerify('change')}
                    disabled={busy}
                    style={[
                      styles.primaryBtn,
                      { borderColor: theme.accent, backgroundColor: theme.accentSoft, opacity: busy ? 0.5 : 1 },
                    ]}
                    accessibilityRole="button"
                    accessibilityLabel="修改 PIN"
                    accessibilityState={{ disabled: busy, busy: busy }}
                  >
                    <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>修改 PIN</Text>
                  </Pressable>
                  <Pressable
                    onPress={confirmDisable}
                    disabled={busy}
                    style={[
                      styles.dangerBtn,
                      { borderColor: theme.danger, opacity: busy ? 0.5 : 1 },
                    ]}
                    accessibilityRole="button"
                    accessibilityLabel="关闭应用锁"
                    accessibilityState={{ disabled: busy, busy: busy }}
                  >
                    <Text style={[type.body, { color: theme.danger, fontWeight: '600' }]}>关闭应用锁</Text>
                  </Pressable>
                </>
              ) : (
                <Pressable
                  onPress={enterSetup}
                  disabled={busy}
                  style={[
                    styles.primaryBtn,
                    { borderColor: theme.accent, backgroundColor: theme.accentSoft, opacity: busy ? 0.5 : 1 },
                  ]}
                  accessibilityRole="button"
                  accessibilityLabel="开启应用锁"
                  accessibilityState={{ disabled: busy, busy: busy }}
                >
                  <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>
                    {busy ? '处理中…' : '开启应用锁'}
                  </Text>
                </Pressable>
              )}
            </View>
          ) : null}

          {stage === 'setup' ? (
            <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
              <PinField
                label="新 PIN"
                value={pinA}
                onChangeText={setPinA}
                placeholder="6 位数字"
                labelText="新 PIN 输入框"
              />
              <PinField
                label="确认 PIN"
                value={pinB}
                onChangeText={setPinB}
                placeholder="再输入一次"
                labelText="确认 PIN 输入框"
              />
              <View style={styles.footer}>
                <Pressable
                  onPress={() => void submitSetup()}
                  disabled={busy}
                  style={[
                    styles.primaryBtn,
                    { borderColor: theme.accent, backgroundColor: theme.accentSoft, opacity: busy ? 0.5 : 1 },
                  ]}
                  accessibilityRole="button"
                  accessibilityLabel="开启应用锁"
                  accessibilityState={{ disabled: busy, busy: busy }}
                >
                  <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>
                    {busy ? '开启中…' : '开启应用锁'}
                  </Text>
                </Pressable>
                <Pressable
                  onPress={() => setStage('idle')}
                  disabled={busy}
                  style={styles.cancelBtn}
                  accessibilityRole="button"
                  accessibilityLabel="取消"
                >
                  <Text style={[type.meta, { color: theme.text2 }]}>取消</Text>
                </Pressable>
              </View>
            </View>
          ) : null}

          {stage === 'verify' ? (
            <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
              <PinField
                label="原 PIN"
                value={oldPin}
                onChangeText={setOldPin}
                placeholder="输入当前 PIN"
                labelText="原 PIN 输入框"
              />
              <View style={styles.footer}>
                <Pressable
                  onPress={() => void submitVerify()}
                  disabled={busy}
                  style={[
                    styles.primaryBtn,
                    { borderColor: theme.accent, backgroundColor: theme.accentSoft, opacity: busy ? 0.5 : 1 },
                  ]}
                  accessibilityRole="button"
                  accessibilityLabel={purpose === 'disable' ? '验证并关闭' : '验证并修改 PIN'}
                  accessibilityState={{ disabled: busy, busy: busy }}
                >
                  <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>
                    {busy ? '验证中…' : '继续'}
                  </Text>
                </Pressable>
                {biometric ? (
                  <Pressable
                    onPress={() => void onBiometric()}
                    disabled={busy}
                    style={[styles.secondaryBtn, { borderColor: theme.line }]}
                    accessibilityRole="button"
                    accessibilityLabel="用生物识别验证"
                    accessibilityState={{ disabled: busy, busy: busy }}
                  >
                    <Text style={[type.meta, { color: theme.accent, fontWeight: '600' }]}>
                      用指纹 / 人脸验证
                    </Text>
                  </Pressable>
                ) : null}
                <Pressable
                  onPress={() => setStage('idle')}
                  disabled={busy}
                  style={styles.cancelBtn}
                  accessibilityRole="button"
                  accessibilityLabel="取消"
                >
                  <Text style={[type.meta, { color: theme.text2 }]}>取消</Text>
                </Pressable>
              </View>
            </View>
          ) : null}

          {stage === 'change' ? (
            <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
              <PinField
                label="新 PIN"
                value={pinA}
                onChangeText={setPinA}
                placeholder="6 位数字"
                labelText="新 PIN 输入框"
              />
              <PinField
                label="确认新 PIN"
                value={pinB}
                onChangeText={setPinB}
                placeholder="再输入一次"
                labelText="确认新 PIN 输入框"
              />
              <View style={styles.footer}>
                <Pressable
                  onPress={() => void submitChange()}
                  disabled={busy}
                  style={[
                    styles.primaryBtn,
                    { borderColor: theme.accent, backgroundColor: theme.accentSoft, opacity: busy ? 0.5 : 1 },
                  ]}
                  accessibilityRole="button"
                  accessibilityLabel="保存新 PIN"
                  accessibilityState={{ disabled: busy, busy: busy }}
                >
                  <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>
                    {busy ? '保存中…' : '保存新 PIN'}
                  </Text>
                </Pressable>
                <Pressable
                  onPress={() => setStage('idle')}
                  disabled={busy}
                  style={styles.cancelBtn}
                  accessibilityRole="button"
                  accessibilityLabel="取消"
                >
                  <Text style={[type.meta, { color: theme.text2 }]}>取消</Text>
                </Pressable>
              </View>
            </View>
          ) : null}

          <Text style={[type.meta, { color: theme.text3, marginTop: space.md, textAlign: 'center' }]}>
            PIN 只保存在本机，不会上传到服务器
          </Text>
        </ScrollView>
      </KeyboardAvoidingView>
    </Screen>
  );
}

function PinField({
  label,
  value,
  onChangeText,
  placeholder,
  labelText,
}: {
  label: string;
  value: string;
  onChangeText: (v: string) => void;
  placeholder?: string;
  labelText: string;
}) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.fieldRow}>
      <Text style={[type.meta, { color: theme.text2, marginBottom: space.xs }]}>{label}</Text>
      <TextInput
        value={value}
        onChangeText={(v) => onChangeText(sanitizePinInput(v))}
        placeholder={placeholder}
        placeholderTextColor={theme.text3}
        secureTextEntry
        keyboardType="number-pad"
        maxLength={6}
        autoCapitalize="none"
        autoCorrect={false}
        style={[styles.input, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
        accessibilityLabel={labelText}
      />
    </View>
  );
}

function Divider() {
  const { theme } = useTheme();
  return <View style={[styles.divider, { backgroundColor: theme.line }]} />;
}

const styles = StyleSheet.create({
  body: { paddingHorizontal: space.lg, paddingTop: space.md, paddingBottom: 80 },
  card: { borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, overflow: 'hidden' },
  actionCard: { marginTop: space.md, gap: space.sm },
  statusRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: space.md,
    minHeight: 52,
    paddingHorizontal: space.lg,
    paddingVertical: 10,
  },
  fieldRow: { paddingVertical: space.sm, paddingHorizontal: space.lg },
  input: {
    borderRadius: radius.input ?? 8,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 15,
  },
  footer: { paddingHorizontal: space.lg, paddingVertical: space.md, gap: space.sm },
  primaryBtn: {
    height: 42,
    borderRadius: radius.button,
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: 1,
  },
  dangerBtn: {
    height: 42,
    borderRadius: radius.button,
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: 1,
  },
  secondaryBtn: {
    height: 42,
    borderRadius: radius.button,
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: 1,
  },
  cancelBtn: {
    height: 36,
    alignItems: 'center',
    justifyContent: 'center',
  },
  divider: { height: StyleSheet.hairlineWidth, marginLeft: space.lg },
});
