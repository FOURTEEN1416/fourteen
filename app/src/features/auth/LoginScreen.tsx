/**
 * 登录门：一张她的照片，一句轻声的话，两个输入框。
 * 连不上时可以直接换服务器地址，不必为了改一个地址重新打包。
 */

import React, { useEffect, useState } from 'react';
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Modal,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import * as SecureStore from 'expo-secure-store';
import { Ionicons } from '@expo/vector-icons';

import { getSavedApiBase, isValidApiBase, setApiBase } from '../../api/base';
import { ApiError, getBaseUrl, refreshBaseUrl } from '../../api/client';
import { useApp } from '../../store/appStore';
import { Screen } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { space } from '../../theme/tokens';

const LAST_LOGIN_KEY = 'agf.last_login';
const IS_WEB = Platform.OS === 'web';

function readLastLogin(): string | null {
  if (IS_WEB) {
    try {
      return typeof localStorage === 'undefined' ? null : localStorage.getItem(LAST_LOGIN_KEY);
    } catch {
      return null;
    }
  }
  return null;
}

async function rememberLastLogin(id: string): Promise<void> {
  if (IS_WEB) {
    try {
      if (typeof localStorage !== 'undefined') localStorage.setItem(LAST_LOGIN_KEY, id);
    } catch {
      /* noop */
    }
    return;
  }
  await SecureStore.setItemAsync(LAST_LOGIN_KEY, id).catch(() => undefined);
}

interface LoginError {
  code: string;
  status: number;
  detail: string;
  retryAfterSec: number;
}

function classifyError(err: unknown): LoginError {
  const e = err as Partial<ApiError> | null;
  return {
    code: e?.code || 'APP_INTERNAL',
    status: e?.status ?? 0,
    detail: e?.message || '出错了',
    retryAfterSec: e?.retryAfterSec ?? 0,
  };
}

function errorMessage(err: LoginError): string {
  if (err.code === 'APP_OFFLINE' || err.status === 0) {
    return '网络不太好，稍后再试一次';
  }
  if (err.status === 401 || err.code === 'APP_AUTH_REQUIRED') {
    return '账号或密码不正确';
  }
  if (err.status === 409) {
    return '这个账号或邮箱已经有人用了';
  }
  if (err.status === 422) {
    return err.detail || '有几项填写得不太对';
  }
  if (err.code === 'APP_RATE_LIMITED') {
    return err.retryAfterSec > 0
      ? `操作太频繁，请 ${err.retryAfterSec} 秒后再试`
      : '操作太频繁，请稍后再试';
  }
  return err.detail;
}

function Field({
  icon,
  secure,
  value,
  onChangeText,
  placeholder,
  onSubmitEditing,
  returnKeyType,
}: {
  icon: React.ComponentProps<typeof Ionicons>['name'];
  secure?: boolean;
  value: string;
  onChangeText: (text: string) => void;
  placeholder: string;
  onSubmitEditing?: () => void;
  returnKeyType?: 'next' | 'go';
}) {
  const { theme, type } = useTheme();
  const [focused, setFocused] = useState(false);
  const [hidden, setHidden] = useState(Boolean(secure));
  return (
    <View
      style={[
        styles.field,
        { borderColor: focused ? theme.her : theme.line },
      ]}
    >
      <Ionicons name={icon} size={17} color={focused ? theme.her : theme.text3} />
      <TextInput
        value={value}
        onChangeText={onChangeText}
        onFocus={() => setFocused(true)}
        onBlur={() => setFocused(false)}
        secureTextEntry={hidden}
        autoCapitalize="none"
        autoCorrect={false}
        returnKeyType={returnKeyType}
        onSubmitEditing={onSubmitEditing}
        placeholder={placeholder}
        placeholderTextColor={theme.text3}
        style={[
          type.body,
          styles.input,
          { color: theme.text },
          Platform.OS === 'web' ? ({ outlineStyle: 'none' } as unknown as object) : null,
        ]}
      />
      {secure ? (
        <Pressable onPress={() => setHidden((v) => !v)} hitSlop={12}>
          <Ionicons
            name={hidden ? 'eye-off-outline' : 'eye-outline'}
            size={17}
            color={theme.text3}
          />
        </Pressable>
      ) : null}
    </View>
  );
}

export default function LoginScreen() {
  const { theme, type } = useTheme();
  const login = useApp((s) => s.login);
  const register = useApp((s) => s.register);

  const [mode, setMode] = useState<'login' | 'register'>('login');
  const [loginId, setLoginId] = useState('');
  const [password, setPassword] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [email, setEmail] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<LoginError | null>(null);
  const [retryAfter, setRetryAfter] = useState(0);
  const [serverOpen, setServerOpen] = useState(false);
  const [serverUrl, setServerUrl] = useState('');
  const [serverBusy, setServerBusy] = useState(false);
  const [serverMsg, setServerMsg] = useState<string | null>(null);

  useEffect(() => {
    let mounted = true;
    if (IS_WEB) {
      const saved = readLastLogin();
      if (saved) setLoginId(saved);
      return () => {
        mounted = false;
      };
    }
    SecureStore.getItemAsync(LAST_LOGIN_KEY)
      .then((saved) => {
        if (mounted && saved) setLoginId(saved);
      })
      .catch(() => undefined);
    return () => {
      mounted = false;
    };
  }, []);

  useEffect(() => {
    if (retryAfter <= 0) return undefined;
    const timer = setInterval(() => setRetryAfter((v) => Math.max(0, v - 1)), 1000);
    return () => clearInterval(timer);
  }, [retryAfter > 0]);

  const onSubmit = async () => {
    if (submitting || retryAfter > 0) return;
    const id = loginId.trim();
    if (mode === 'register') {
      const name = displayName.trim();
      const mail = email.trim();
      if (!name || !id || !mail || !password) {
        setError({
          code: 'APP_VALIDATION',
          status: 0,
          detail: '昵称、账号、邮箱和密码都要填',
          retryAfterSec: 0,
        });
        return;
      }
      if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(mail)) {
        setError({ code: 'APP_VALIDATION', status: 0, detail: '邮箱格式不太对', retryAfterSec: 0 });
        return;
      }
      if (id.length < 3 || password.length < 8) {
        setError({
          code: 'APP_VALIDATION',
          status: 0,
          detail: '账号至少 3 位，密码至少 8 位',
          retryAfterSec: 0,
        });
        return;
      }
      setSubmitting(true);
      setError(null);
      try {
        await register({ email: mail, username: id, password, displayName: name });
        await rememberLastLogin(id);
      } catch (err) {
        setError(classifyError(err));
      } finally {
        setSubmitting(false);
      }
      return;
    }
    if (!id || !password) {
      setError({ code: 'APP_VALIDATION', status: 0, detail: '请输入账号和密码', retryAfterSec: 0 });
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await login(id, password);
      await rememberLastLogin(id);
    } catch (err) {
      const classified = classifyError(err);
      setError(classified);
      if (classified.code === 'APP_RATE_LIMITED' && classified.retryAfterSec > 0) {
        setRetryAfter(classified.retryAfterSec);
      }
    } finally {
      setSubmitting(false);
    }
  };

  const openServer = () => {
    setServerUrl(getSavedApiBase() || getBaseUrl());
    setServerMsg(null);
    setServerOpen(true);
  };

  const saveServer = async () => {
    const clean = serverUrl.trim().replace(/\/+$/, '');
    if (!isValidApiBase(clean)) {
      setServerMsg('地址要像 http://… 或 https://…');
      return;
    }
    setServerBusy(true);
    setServerMsg(null);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 6000);
    try {
      const res = await fetch(`${clean}/api/health`, { signal: controller.signal });
      if (!res.ok) throw new Error('bad');
      await setApiBase(clean);
      refreshBaseUrl();
      setError(null);
      setServerOpen(false);
    } catch {
      setServerMsg('连不上这个地址，检查一下服务器和网络');
    } finally {
      clearTimeout(timer);
      setServerBusy(false);
    }
  };

  return (
    <Screen padded={false}>
      <KeyboardAvoidingView
        behavior={Platform.OS === 'ios' ? 'padding' : undefined}
        style={{ flex: 1 }}
      >
        <ScrollView
          contentContainerStyle={styles.page}
          keyboardShouldPersistTaps="handled"
          showsVerticalScrollIndicator={false}
        >
          <View style={[styles.hero, { backgroundColor: theme.surface }]}>
            <Text style={[styles.wordmark, { color: theme.text2 }]}>唯一的你</Text>

            <View style={styles.heroCopy}>
              <Text style={[styles.heroLine, { color: theme.text }]}>你来了。</Text>
              <Text style={[styles.heroSub, { color: theme.text2 }]}>有些话，只想说给你听。</Text>
            </View>

            <View style={[styles.heroRule, { backgroundColor: theme.line }]} />
          </View>

          <View style={[styles.sheet, { backgroundColor: theme.surface }]}>
            {mode === 'register' ? (
              <>
                <Field
                  icon="happy-outline"
                  value={displayName}
                  onChangeText={(text) => {
                    setDisplayName(text);
                    if (error) setError(null);
                  }}
                  placeholder="她怎么叫你"
                  returnKeyType="next"
                />
                <Field
                  icon="mail-outline"
                  value={email}
                  onChangeText={(text) => {
                    setEmail(text);
                    if (error) setError(null);
                  }}
                  placeholder="邮箱"
                  returnKeyType="next"
                />
              </>
            ) : null}
            <Field
              icon="person-outline"
              value={loginId}
              onChangeText={(text) => {
                setLoginId(text);
                if (error) setError(null);
              }}
              placeholder="账号"
              returnKeyType="next"
            />
            <Field
              icon="lock-closed-outline"
              secure
              value={password}
              onChangeText={(text) => {
                setPassword(text);
                if (error) setError(null);
              }}
              placeholder="密码"
              returnKeyType="go"
              onSubmitEditing={() => void onSubmit()}
            />

            {error ? (
              <View style={styles.error}>
                <Ionicons name="alert-circle-outline" size={15} color={theme.danger} />
                <Text style={[type.meta, { color: theme.danger, flex: 1 }]}>
                  {errorMessage(error)}
                </Text>
              </View>
            ) : null}

            {error && (error.code === 'APP_OFFLINE' || error.status === 0) ? (
              <Pressable onPress={openServer} hitSlop={10}>
                <Text style={[type.meta, { color: theme.her, textAlign: 'center', marginTop: 10 }]}>
                  连不上？换个地址
                </Text>
              </Pressable>
            ) : null}

            <Pressable onPress={() => void onSubmit()} disabled={submitting}>
              <View
                style={[
                  styles.button,
                  { backgroundColor: theme.her, opacity: submitting ? 0.6 : 1 },
                ]}
              >
                <Text style={styles.buttonText}>
                  {submitting
                    ? mode === 'register'
                      ? '正在创建…'
                      : '正在进去…'
                    : mode === 'register'
                      ? '创建账号'
                      : '进去'}
                </Text>
              </View>
            </Pressable>

            <Pressable
              onPress={() => {
                setMode((m) => (m === 'login' ? 'register' : 'login'));
                setError(null);
              }}
              hitSlop={8}
              style={{ marginTop: 14 }}
            >
              <Text style={[type.meta, { color: theme.text2, textAlign: 'center' }]}>
                {mode === 'register' ? '已经有账号了，去登录' : '还没有账号？创建一个'}
              </Text>
            </Pressable>

            {retryAfter > 0 ? (
              <Text style={[type.meta, { color: theme.text3, textAlign: 'center', marginTop: 10 }]}>
                {`请等待 ${retryAfter} 秒`}
              </Text>
            ) : null}

            <View style={styles.quiet}>
              <View style={[styles.quietDot, { backgroundColor: theme.her }]} />
              <Text style={[type.badge, { color: theme.text3, letterSpacing: 0.4 }]}>
                只属于你 · 不对外可见 · 随时可以离开
              </Text>
            </View>
          </View>
        </ScrollView>
      </KeyboardAvoidingView>

      <Modal transparent visible={serverOpen} animationType="fade" onRequestClose={() => setServerOpen(false)}>
        <Pressable
          style={[styles.serverBackdrop, { backgroundColor: theme.overlay }]}
          onPress={() => setServerOpen(false)}
        >
          <Pressable
            style={[styles.serverCard, { backgroundColor: theme.surface, borderColor: theme.line }]}
            onPress={(e) => e.stopPropagation()}
          >
            <View style={styles.serverHead}>
              <Text style={[type.title, { color: theme.text, fontSize: 19 }]}>她的服务器</Text>
              <Pressable onPress={() => setServerOpen(false)} hitSlop={12}>
                <Ionicons name="close" size={20} color={theme.text3} />
              </Pressable>
            </View>
            <Text style={[type.meta, { color: theme.text2, lineHeight: 19, marginTop: 6 }]}>
              填你部署后端的地址。连上后，这台设备会记住它。
            </Text>
            <TextInput
              value={serverUrl}
              onChangeText={(text) => {
                setServerUrl(text);
                setServerMsg(null);
              }}
              placeholder="https://…"
              placeholderTextColor={theme.text3}
              autoCapitalize="none"
              autoCorrect={false}
              style={[
                styles.serverInput,
                { color: theme.text, borderColor: theme.line, backgroundColor: theme.surface2 },
              ]}
            />
            {serverMsg ? (
              <Text style={[type.meta, { color: theme.danger, marginTop: 8 }]}>{serverMsg}</Text>
            ) : null}
            <Pressable onPress={() => void saveServer()} disabled={serverBusy}>
              <View style={[styles.serverBtn, { backgroundColor: theme.her, opacity: serverBusy ? 0.6 : 1 }]}>
                {serverBusy ? (
                  <ActivityIndicator color="#FFFDF8" size="small" />
                ) : (
                  <Text style={styles.serverBtnText}>连接</Text>
                )}
              </View>
            </Pressable>
          </Pressable>
        </Pressable>
      </Modal>
    </Screen>
  );
}

const styles = StyleSheet.create({
  page: { flexGrow: 1, backgroundColor: '#FFFFFF' },
  hero: {
    height: 470,
    width: '100%',
    justifyContent: 'space-between',
    overflow: 'hidden',
  },
  heroRule: { height: StyleSheet.hairlineWidth, marginHorizontal: 28 },
  wordmark: {
    fontSize: 13,
    letterSpacing: 5,
    textAlign: 'center',
    marginTop: 34,
    fontWeight: '500',
  },
  heroCopy: { paddingHorizontal: 28, paddingBottom: 34 },
  heroLine: { fontSize: 34, fontWeight: '600', letterSpacing: 1 },
  heroSub: { fontSize: 14, marginTop: 10 },

  sheet: {
    flex: 1,
    marginTop: -22,
    borderTopLeftRadius: 22,
    borderTopRightRadius: 22,
    paddingHorizontal: 28,
    paddingTop: 30,
    paddingBottom: 36,
  },
  field: {
    flexDirection: 'row',
    alignItems: 'center',
    height: 52,
    gap: 10,
    borderBottomWidth: StyleSheet.hairlineWidth,
  },
  input: { flex: 1, height: '100%', paddingVertical: 0, fontSize: 16 },
  error: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    marginTop: 12,
  },
  quiet: {
    marginTop: 'auto',
    paddingTop: space.xl,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 6,
  },
  quietDot: { width: 4, height: 4, borderRadius: 2 },
  button: {
    marginTop: 24,
    height: 50,
    borderRadius: 8,
    alignItems: 'center',
    justifyContent: 'center',
  },
  buttonText: { color: '#FFFBF4', fontSize: 16, fontWeight: '600', letterSpacing: 1 },
  serverBackdrop: { flex: 1, justifyContent: 'center', paddingHorizontal: space.lg },
  serverCard: { borderRadius: 14, borderWidth: StyleSheet.hairlineWidth, padding: space.lg },
  serverHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  serverInput: {
    marginTop: 14,
    height: 46,
    borderRadius: 8,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 12,
    fontSize: 14,
  },
  serverBtn: {
    marginTop: 16,
    height: 44,
    borderRadius: 8,
    alignItems: 'center',
    justifyContent: 'center',
  },
  serverBtnText: { color: '#FFFDF8', fontSize: 15, fontWeight: '600' },
});