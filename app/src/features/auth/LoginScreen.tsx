/**
 * 登录门：她的照片、一句轻声的话、两个输入框。
 * 连不上时可以直接换服务器地址，不必为了改一个地址重新打包。
 *
 * 2026-12-16 打磨：顶部整幅角色立绘（沉浸式，压在状态栏下）+ 底部渐变遮罩 +
 * 圆角白色表单片；标题去掉原来的全角句号「。」（34px 下渲成大空心圆，像大逗号，已改掉）。
 */

import React, { useEffect, useState } from 'react';
import {
  ActivityIndicator,
  Image,
  KeyboardAvoidingView,
  Modal,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  useWindowDimensions,
  View,
} from 'react-native';
import * as SecureStore from 'expo-secure-store';
import { Ionicons } from '@expo/vector-icons';
import { LinearGradient } from 'expo-linear-gradient';
import { StatusBar } from 'expo-status-bar';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { getSavedApiBase, isValidApiBase, setApiBase } from '../../api/base';
import { ApiError, getBaseUrl, refreshBaseUrl } from '../../api/client';
import { useApp } from '../../store/appStore';
import { Screen } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { onPhoto, radius, shadow, space } from '../../theme/tokens';

const LAST_LOGIN_KEY = 'agf.last_login';
const IS_WEB = Platform.OS === 'web';
const HERO_IMAGE = require('../../../assets/characters/shisi/portrait.jpg');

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
  if (err.code === 'APP_VALIDATION') {
    return err.detail;
  }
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
        {
          backgroundColor: focused ? theme.surface : theme.surface2,
          borderColor: focused ? theme.accent : 'transparent',
        },
      ]}
    >
      <Ionicons name={icon} size={18} color={focused ? theme.accent : theme.text3} />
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
            size={18}
            color={theme.text3}
          />
        </Pressable>
      ) : null}
    </View>
  );
}

export default function LoginScreen() {
  const { theme, type } = useTheme();
  const insets = useSafeAreaInsets();
  const { width: winWidth, height: winHeight } = useWindowDimensions();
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

  const isRegister = mode === 'register';
  const dark = theme.name === 'ink';
  const offlineError = Boolean(
    error && (error.code === 'APP_OFFLINE' || (error.status === 0 && error.code !== 'APP_VALIDATION')),
  );
  // 竖版立绘 2:3，顶部对齐裁切：保证脸和上半身始终在画面里；
  // 注册态字段多两个，收一点立绘让表单尽量一屏放下
  const columnWidth = Math.min(winWidth, 560);
  const heroHeight = Math.max(
    isRegister ? 300 : 330,
    Math.min(Math.round(winHeight * (isRegister ? 0.42 : 0.56)), 520),
  );
  const submitLabel = submitting
    ? isRegister
      ? '正在创建…'
      : '正在进去…'
    : isRegister
      ? '创建账号'
      : '进去';

  return (
    <Screen padded={false} edges={[]}>
      <StatusBar style="light" />
      <KeyboardAvoidingView
        behavior={Platform.OS === 'ios' ? 'padding' : undefined}
        style={{ flex: 1 }}
      >
        <ScrollView
          contentContainerStyle={[styles.page, { backgroundColor: theme.bg }]}
          keyboardShouldPersistTaps="handled"
          showsVerticalScrollIndicator={false}
        >
          <View style={[styles.hero, { height: heroHeight, backgroundColor: theme.surface2 }]}>
            <Image
              source={HERO_IMAGE}
              style={[styles.heroImage, { height: columnWidth * 1.5 }]}
              resizeMode="cover"
            />
            <LinearGradient
              pointerEvents="none"
              style={StyleSheet.absoluteFill}
              colors={[onPhoto.scrimTop, 'transparent']}
              locations={[0, 0.34]}
            />
            <LinearGradient
              pointerEvents="none"
              style={StyleSheet.absoluteFill}
              colors={['transparent', onPhoto.scrimMid, onPhoto.scrimBottom]}
              locations={[0.2, 0.56, 1]}
            />

            <Text style={[styles.wordmark, { marginTop: insets.top + 16 }]}>唯一的你</Text>

            <View style={styles.heroCopy}>
              <View style={[styles.inkBar, { backgroundColor: theme.accent }]} />
              <Text style={styles.heroLine}>你来了</Text>
              <Text style={styles.heroSub}>有些话，只想说给你听。</Text>
            </View>
          </View>

          <View
            style={[
              styles.sheet,
              {
                backgroundColor: theme.surface,
                paddingBottom: Math.max(insets.bottom, 16) + 20,
              },
            ]}
          >
            {isRegister ? (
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
              <View style={[styles.error, { backgroundColor: theme.surface2 }]}>
                <Ionicons name="alert-circle-outline" size={15} color={theme.danger} />
                <Text style={[type.meta, { color: theme.danger, flex: 1 }]}>
                  {errorMessage(error)}
                </Text>
              </View>
            ) : null}

            {offlineError ? (
              <Pressable onPress={openServer} hitSlop={10}>
                <Text
                  style={[
                    type.meta,
                    { color: theme.accent, textAlign: 'center', marginTop: 10, fontWeight: '600' },
                  ]}
                >
                  连不上？换个地址
                </Text>
              </Pressable>
            ) : null}

            <Pressable
              onPress={() => void onSubmit()}
              disabled={submitting}
              accessibilityRole="button"
              style={({ pressed }) => [
                styles.buttonPress,
                { opacity: submitting ? 0.72 : pressed ? 0.9 : 1 },
              ]}
            >
              <View
                style={[
                  styles.button,
                  { backgroundColor: theme.accent },
                  shadow('pressed', dark),
                ]}
              >
                {submitting ? (
                  <ActivityIndicator size="small" color={onPhoto.text} style={{ marginRight: 8 }} />
                ) : null}
                <Text style={styles.buttonText}>{submitLabel}</Text>
                {!submitting ? (
                  <Ionicons
                    name="arrow-forward"
                    size={17}
                    color={onPhoto.text}
                    style={{ marginLeft: 6 }}
                  />
                ) : null}
              </View>
            </Pressable>

            <Pressable
              onPress={() => {
                setMode((m) => (m === 'login' ? 'register' : 'login'));
                setError(null);
              }}
              hitSlop={8}
              accessibilityRole="button"
              style={styles.switchWrap}
            >
              <Text style={[type.meta, { color: theme.text2 }]}>
                {isRegister ? '已经有账号了，' : '还没有账号？'}
                <Text style={{ color: theme.accent, fontWeight: '600' }}>
                  {isRegister ? '去登录' : '创建一个'}
                </Text>
              </Text>
            </Pressable>

            {retryAfter > 0 ? (
              <Text style={[type.meta, { color: theme.text3, textAlign: 'center', marginTop: 10 }]}>
                {`请等待 ${retryAfter} 秒`}
              </Text>
            ) : null}

            <View style={styles.quiet}>
              <View style={[styles.quietDot, { backgroundColor: theme.accent }]} />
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
                { color: theme.text, backgroundColor: theme.surface2 },
              ]}
            />
            {serverMsg ? (
              <Text style={[type.meta, { color: theme.danger, marginTop: 8 }]}>{serverMsg}</Text>
            ) : null}
            <Pressable onPress={() => void saveServer()} disabled={serverBusy}>
              <View
                style={[
                  styles.serverBtn,
                  { backgroundColor: theme.accent, opacity: serverBusy ? 0.6 : 1 },
                ]}
              >
                {serverBusy ? (
                  <ActivityIndicator color={onPhoto.text} size="small" />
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
  page: { flexGrow: 1 },

  hero: {
    width: '100%',
    overflow: 'hidden',
  },
  heroImage: {
    position: 'absolute',
    top: 0,
    left: 0,
    width: '100%',
  },
  wordmark: {
    width: '100%',
    textAlign: 'center',
    color: onPhoto.text,
    fontSize: 14,
    fontWeight: '600',
    letterSpacing: 6,
    textShadowColor: onPhoto.textShadow,
    textShadowOffset: { width: 0, height: 1 },
    textShadowRadius: 8,
  },
  heroCopy: {
    position: 'absolute',
    left: 0,
    right: 0,
    bottom: 48,
    paddingHorizontal: space.xxl,
  },
  inkBar: {
    width: 28,
    height: 3,
    borderRadius: radius.pill,
    marginBottom: space.md2,
  },
  heroLine: {
    color: onPhoto.text,
    fontSize: 34,
    lineHeight: 44,
    fontWeight: '700',
    letterSpacing: 2,
    textShadowColor: onPhoto.textShadow,
    textShadowOffset: { width: 0, height: 1 },
    textShadowRadius: 10,
  },
  heroSub: {
    color: onPhoto.subtext,
    fontSize: 14.5,
    lineHeight: 21,
    marginTop: space.sm,
    letterSpacing: 0.4,
  },

  sheet: {
    flex: 1,
    marginTop: -26,
    borderTopLeftRadius: 28,
    borderTopRightRadius: 28,
    paddingHorizontal: space.xxl,
    paddingTop: 26,
    overflow: 'hidden',
  },
  field: {
    flexDirection: 'row',
    alignItems: 'center',
    height: 54,
    gap: 10,
    paddingHorizontal: 14,
    marginBottom: space.md,
    borderRadius: radius.card,
    borderWidth: 1,
  },
  input: { flex: 1, height: '100%', paddingVertical: 0, fontSize: 16 },
  error: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    paddingHorizontal: 12,
    paddingVertical: 9,
    borderRadius: radius.card,
  },
  buttonPress: { marginTop: space.xl2 },
  button: {
    height: 52,
    borderRadius: radius.pill,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
  },
  buttonText: {
    color: onPhoto.text,
    fontSize: 16.5,
    fontWeight: '700',
    letterSpacing: 2,
  },
  switchWrap: { marginTop: space.lg, alignItems: 'center' },
  quiet: {
    marginTop: 'auto',
    paddingTop: space.xl2,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 6,
  },
  quietDot: { width: 4, height: 4, borderRadius: 2 },

  serverBackdrop: { flex: 1, justifyContent: 'center', paddingHorizontal: space.lg },
  serverCard: { borderRadius: 18, borderWidth: StyleSheet.hairlineWidth, padding: space.xl },
  serverHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  serverInput: {
    marginTop: 14,
    height: 48,
    borderRadius: radius.card,
    paddingHorizontal: 14,
    fontSize: 14,
  },
  serverBtn: {
    marginTop: 16,
    height: 46,
    borderRadius: radius.pill,
    alignItems: 'center',
    justifyContent: 'center',
  },
  serverBtnText: { color: onPhoto.text, fontSize: 15, fontWeight: '700', letterSpacing: 1 },
});