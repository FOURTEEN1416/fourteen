/**
 * 账号与安全总览（1.8.0，P0-1）。
 *
 * 入口：修改密码 / 协议与同意 / 数据导出 / 已登录设备 / 注销账号 / 邀请码注册。
 * 子页由主控按导航路径注册；本页只通过 useAppNavigate() 传路径。
 * 注销走二次确认：先 Alert 提示，再在表单里输入确认文案才放行；回执只说「已受理」。
 */

import React, { useState } from 'react';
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

import { saveTokens } from '../../api/client';
import { deleteAccount, registerByInvite } from '../../api/accountApi';
import { AppBar, Screen } from '../../components/ui';
import { useApp } from '../../store/appStore';
import { useAppNavigate } from '../../navigation/appNavigate';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

const CONFIRM_TEXT = '注销';

export default function AccountScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const boot = useApp((s) => s.boot);
  const refresh = useApp((s) => s.refresh);
  const go = useAppNavigate();

  const [showRegister, setShowRegister] = useState(false);
  const [login, setLogin] = useState('');
  const [password, setPassword] = useState('');
  const [inviteCode, setInviteCode] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [registering, setRegistering] = useState(false);

  const [deleting, setDeleting] = useState(false);
  const [gateOpen, setGateOpen] = useState(false);
  const [confirmGate, setConfirmGate] = useState('');

  const meName = boot?.user?.display_name || boot?.user?.username || '你';
  const meLogin = boot?.user?.username || '';

  const submitRegister = async () => {
    if (!login.trim() || !password) {
      Alert.alert('还没填完整', '请填写账号和密码');
      return;
    }
    setRegistering(true);
    try {
      const res = await registerByInvite({
        login: login.trim(),
        password,
        invite_code: inviteCode.trim() || undefined,
        display_name: displayName.trim() || undefined,
      });
      if (res.access_token && res.refresh_token) {
        await saveTokens(res.access_token, res.refresh_token);
        await refresh();
        Alert.alert('注册成功', '已经为你登录，去看看她吧');
      } else {
        Alert.alert('注册已受理', '请返回登录页使用新账号登录');
      }
    } catch (err) {
      Alert.alert('注册没成功', err instanceof Error ? err.message : '再试一次');
    } finally {
      setRegistering(false);
    }
  };

  const confirmDeleteFlow = () => {
    Alert.alert('注销账号', '注销后角色、记忆与聊天记录都不可恢复。确定继续吗？', [
      { text: '再想想', style: 'cancel' },
      {
        text: '继续注销',
        style: 'destructive',
        onPress: () => {
          setConfirmGate('');
          setGateOpen(true);
        },
      },
    ]);
  };

  const submitDelete = async () => {
    if (confirmGate.trim() !== CONFIRM_TEXT) return;
    setDeleting(true);
    try {
      await deleteAccount(CONFIRM_TEXT);
      // 回执口径与 Web 一致：只说「已受理」，不展开残留数据明细。
      Alert.alert('已受理', '账号注销请求已提交', [
        {
          text: '好',
          onPress: async () => {
            await refresh();
            onBack();
          },
        },
      ]);
    } catch (err) {
      Alert.alert('注销没受理', err instanceof Error ? err.message : '再试一次');
    } finally {
      setDeleting(false);
    }
  };

  return (
    <Screen padded={false}>
      <AppBar title="账号与安全" onBack={onBack} />
      <KeyboardAvoidingView
        behavior={Platform.OS === 'ios' ? 'padding' : undefined}
        style={{ flex: 1 }}
      >
        <ScrollView contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled" showsVerticalScrollIndicator={false}>
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <View style={styles.row}>
              <Text style={[type.body, { color: theme.text, fontSize: 16 }]}>当前账号</Text>
              <Text style={[type.meta, { color: theme.text2 }]} numberOfLines={1}>
                {meName}
                {meLogin ? `（${meLogin}）` : ''}
              </Text>
            </View>
            <Divider />
            <EntryRow
              icon="key-outline"
              title="修改密码"
              subtitle="定期换一个更安心"
              label="进入修改密码"
              onPress={() => go('/settings/account/password', () => undefined)}
            />
            <Divider />
            <EntryRow
              icon="document-text-outline"
              title="协议与同意"
              subtitle="同意状态、版本与撤回"
              label="进入协议与同意"
              onPress={() => go('/settings/account/consent', () => undefined)}
            />
            <Divider />
            <EntryRow
              icon="download-outline"
              title="数据导出"
              subtitle="清单与聊天记录分页查看"
              label="进入数据导出"
              onPress={() => go('/settings/account/export', () => undefined)}
            />
            <Divider />
            <EntryRow
              icon="hardware-chip-outline"
              title="已登录设备"
              subtitle="查看并远程注销其他设备"
              label="进入已登录设备"
              onPress={() => go('/settings/account/devices', () => undefined)}
            />
          </View>

          <Text style={[styles.section, type.eyebrow, { color: theme.text2 }]}>邀请码注册</Text>
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <Pressable
              onPress={() => setShowRegister((v) => !v)}
              style={styles.row}
              accessibilityRole="button"
              accessibilityLabel={showRegister ? '收起邀请码注册表单' : '展开邀请码注册表单'}
              accessibilityState={{ expanded: showRegister }}
            >
              <View style={{ flex: 1 }}>
                <Text style={[type.body, { color: theme.text, fontSize: 16 }]}>用邀请码注册新账号</Text>
                <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]} numberOfLines={1}>
                  已有邀请码可在这里直接注册
                </Text>
              </View>
              <Ionicons name={showRegister ? 'chevron-up' : 'chevron-forward'} size={15} color={theme.text3} />
            </Pressable>

            {showRegister ? (
              <View style={styles.form}>
                <Field label="账号" value={login} onChangeText={setLogin} placeholder="邮箱或手机号" labelText="账号输入框" />
                <Field label="密码" value={password} onChangeText={setPassword} placeholder="设置密码" secure labelText="密码输入框" />
                <Field label="邀请码" value={inviteCode} onChangeText={setInviteCode} placeholder="选填" labelText="邀请码输入框" />
                <Field label="昵称" value={displayName} onChangeText={setDisplayName} placeholder="选填" labelText="昵称输入框" />
                <Pressable
                  onPress={() => void submitRegister()}
                  disabled={registering}
                  style={[
                    styles.primaryBtn,
                    { borderColor: theme.accent, backgroundColor: theme.accentSoft, opacity: registering ? 0.5 : 1 },
                  ]}
                  accessibilityRole="button"
                  accessibilityLabel="提交邀请码注册"
                  accessibilityState={{ disabled: registering, busy: registering }}
                >
                  <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>
                    {registering ? '提交中…' : '注册'}
                  </Text>
                </Pressable>
              </View>
            ) : null}
          </View>

          <Text style={[styles.section, type.eyebrow, { color: theme.danger }]}>危险操作</Text>
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <Pressable
              onPress={confirmDeleteFlow}
              style={styles.row}
              accessibilityRole="button"
              accessibilityLabel="注销账号（二次确认）"
            >
              <Text style={[type.body, { color: theme.danger, fontSize: 16 }]}>注销账号</Text>
              <Ionicons name="chevron-forward" size={15} color={theme.text3} />
            </Pressable>

            {gateOpen ? (
              <View style={styles.form}>
                <Text style={[type.meta, { color: theme.text2, marginBottom: space.sm }]}>
                  输入「{CONFIRM_TEXT}」确认注销当前账号
                </Text>
                <TextInput
                  value={confirmGate}
                  onChangeText={setConfirmGate}
                  placeholder={CONFIRM_TEXT}
                  placeholderTextColor={theme.text3}
                  autoCapitalize="none"
                  style={[styles.input, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
                  accessibilityLabel="注销确认文案输入框"
                />
                <Pressable
                  onPress={() => void submitDelete()}
                  disabled={confirmGate.trim() !== CONFIRM_TEXT || deleting}
                  style={[
                    styles.primaryBtn,
                    {
                      borderColor: theme.danger,
                      backgroundColor: theme.surface2,
                      opacity: confirmGate.trim() !== CONFIRM_TEXT || deleting ? 0.4 : 1,
                    },
                  ]}
                  accessibilityRole="button"
                  accessibilityLabel="确认注销账号"
                  accessibilityState={{
                    disabled: confirmGate.trim() !== CONFIRM_TEXT || deleting,
                    busy: deleting,
                  }}
                >
                  <Text style={[type.body, { color: theme.danger, fontWeight: '600' }]}>
                    {deleting ? '受理中…' : '确认注销'}
                  </Text>
                </Pressable>
              </View>
            ) : null}
          </View>

          <Text style={[type.meta, { color: theme.text3, textAlign: 'center', marginTop: space.lg }]}>
            账号数据按用户严格隔离，不会串到别的角色
          </Text>
        </ScrollView>
      </KeyboardAvoidingView>
    </Screen>
  );
}

function EntryRow({
  icon,
  title,
  subtitle,
  label,
  onPress,
}: {
  icon: keyof typeof Ionicons.glyphMap;
  title: string;
  subtitle: string;
  label: string;
  onPress: () => void;
}) {
  const { theme, type } = useTheme();
  return (
    <Pressable onPress={onPress} style={styles.row} accessibilityRole="button" accessibilityLabel={label}>
      <View style={[styles.entryIcon, { backgroundColor: theme.surface2, borderColor: theme.line }]}>
        <Ionicons name={icon} size={18} color={theme.accent} />
      </View>
      <View style={{ flex: 1 }}>
        <Text style={[type.body, { color: theme.text, fontSize: 16 }]}>{title}</Text>
        <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]} numberOfLines={1}>
          {subtitle}
        </Text>
      </View>
      <Ionicons name="chevron-forward" size={15} color={theme.text3} />
    </Pressable>
  );
}

function Field({
  label,
  value,
  onChangeText,
  placeholder,
  secure,
  labelText,
}: {
  label: string;
  value: string;
  onChangeText: (v: string) => void;
  placeholder?: string;
  secure?: boolean;
  labelText: string;
}) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.fieldRow}>
      <Text style={[type.meta, { color: theme.text2, marginBottom: space.xs }]}>{label}</Text>
      <TextInput
        value={value}
        onChangeText={onChangeText}
        placeholder={placeholder}
        placeholderTextColor={theme.text3}
        secureTextEntry={secure}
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
  section: { marginTop: space.lg, marginBottom: space.sm },
  card: { borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, overflow: 'hidden' },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    minHeight: 54,
    paddingHorizontal: space.lg,
    paddingVertical: 10,
  },
  entryIcon: {
    width: 36,
    height: 36,
    borderRadius: radius.sm,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  divider: { height: StyleSheet.hairlineWidth, marginLeft: space.lg },
  form: { paddingHorizontal: space.lg, paddingVertical: space.md, gap: space.sm },
  fieldRow: { paddingVertical: space.xs },
  input: {
    borderRadius: radius.input ?? 8,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 15,
  },
  primaryBtn: {
    height: 42,
    borderRadius: radius.button,
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: 1,
    marginTop: space.sm,
  },
});
