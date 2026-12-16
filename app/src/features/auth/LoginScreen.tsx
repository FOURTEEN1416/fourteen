/**
 * 登录门 · 纸间扉页（Paper Atelier）
 *
 * 视觉基线：《工程制图学习系统》纸间设计系统（纸纹底 + 淡彩水彩角 + 撕纸页眉 + 宋体骨架 +
 * 青石墨 / 陶土批注色 + 硫酸纸信笺 + 纸上的墨线输入）。
 * 一张纸、一封写着「你来了」的信、一张贴在信上的她的印刷小像；不用大图渐变、胶囊按钮与塑料投影。
 *
 * 素材：assets/paper/（纸纹 / 水彩角 / 撕边）、assets/characters/shisi/portrait-print.jpg（压印印刷稿）、
 * assets/fonts/NotoSerifSC-SemiBold.ttf（思源宋体子集，仅扉页固定文案用字，SIL OFL）。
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
import { useFonts } from 'expo-font';
import { StatusBar } from 'expo-status-bar';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { getSavedApiBase, isValidApiBase, setApiBase } from '../../api/base';
import { ApiError, getBaseUrl, refreshBaseUrl } from '../../api/client';
import { useApp } from '../../store/appStore';
import { Screen } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { cover, space } from '../../theme/tokens';

const LAST_LOGIN_KEY = 'agf.last_login';
const IS_WEB = Platform.OS === 'web';

const PAPER_GRAIN = require('../../../assets/paper/paper-grain.webp');
const WATERCOLOR = require('../../../assets/paper/watercolor-corner.webp');
const TORN_EDGE = require('../../../assets/paper/torn-edge.webp');
const PORTRAIT = require('../../../assets/characters/shisi/portrait-print.jpg');
const SERIF_FONT = require('../../../assets/fonts/NotoSerifSC-SemiBold.ttf');
const SERIF_FAMILY = 'NotoSerifSC-SemiBold';
const SERIF_FALLBACK = Platform.select({
  ios: 'Songti SC',
  android: 'serif',
  default: '"Songti SC", "Noto Serif SC", serif',
});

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
  label,
  serifFamily,
  secure,
  value,
  onChangeText,
  placeholder,
  onSubmitEditing,
  returnKeyType,
}: {
  label: string;
  serifFamily: string;
  secure?: boolean;
  value: string;
  onChangeText: (text: string) => void;
  placeholder: string;
  onSubmitEditing?: () => void;
  returnKeyType?: 'next' | 'go';
}) {
  const { type } = useTheme();
  const [focused, setFocused] = useState(false);
  const [hidden, setHidden] = useState(Boolean(secure));
  return (
    <View style={styles.field}>
      <Text style={[styles.fieldLabel, { fontFamily: serifFamily }]}>{label}</Text>
      <View style={styles.inputRow}>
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
          placeholderTextColor={cover.graphite}
          selectionColor={cover.indigoInk}
          style={[
            type.body,
            styles.input,
            { color: cover.ink },
            Platform.OS === 'web' ? ({ outlineStyle: 'none' } as unknown as object) : null,
          ]}
        />
        {secure ? (
          <Pressable
            onPress={() => setHidden((v) => !v)}
            hitSlop={12}
            accessibilityRole="button"
            accessibilityLabel={hidden ? '显示密码' : '隐藏密码'}
          >
            <Ionicons
              name={hidden ? 'eye-off-outline' : 'eye-outline'}
              size={18}
              color={cover.graphite}
            />
          </Pressable>
        ) : null}
      </View>
      <View style={styles.inputLineSlot}>
        <View
          style={[
            styles.inputLine,
            focused ? styles.inputLineFocus : null,
          ]}
        />
      </View>
    </View>
  );
}

export default function LoginScreen() {
  const { type } = useTheme();
  const insets = useSafeAreaInsets();
  const { width: winWidth, height: winHeight } = useWindowDimensions();
  const [fontsLoaded] = useFonts({ [SERIF_FAMILY]: SERIF_FONT });
  const serifFamily = fontsLoaded ? SERIF_FAMILY : (SERIF_FALLBACK as string);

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
  const offlineError = Boolean(
    error && (error.code === 'APP_OFFLINE' || (error.status === 0 && error.code !== 'APP_VALIDATION')),
  );
  const submitLabel = submitting
    ? isRegister
      ? '正在创建…'
      : '正在进去…'
    : isRegister
      ? '创建账号'
      : '进去';
  const columnWidth = Math.min(winWidth, 560);
  const wcWidth = columnWidth * 0.96;
  const wcHeight = (wcWidth * 470) / 540;
  // 纸纹铺满整屏：显式平铺网格（不依赖各端对 resizeMode="repeat" 的实现差异）
  const TILE = 360;
  const tileCols = Math.ceil((winWidth + TILE - 1) / TILE);
  const tileRows = Math.ceil((winHeight + TILE - 1) / TILE);

  return (
    <Screen padded={false} edges={[]} paperBackdrop={false}>
      <StatusBar style="dark" />
      <View style={styles.root}>
        {/* 纸面层：整张纸纹 + 右上角水彩与制图弧 + 左下角圆规细弧 */}
        <View pointerEvents="none" style={[StyleSheet.absoluteFill, styles.grainWrap]}>
          {Array.from({ length: tileRows }).map((_, row) => (
            <View key={row} style={styles.grainRow}>
              {Array.from({ length: tileCols }).map((__, col) => (
                <Image key={col} source={PAPER_GRAIN} style={styles.grainTile} />
              ))}
            </View>
          ))}
        </View>
        <Image
          source={WATERCOLOR}
          style={{ position: 'absolute', top: 0, right: 0, width: wcWidth, height: wcHeight }}
          resizeMode="contain"
          pointerEvents="none"
        />
        <View pointerEvents="none" style={styles.arcOuter} />
        <View pointerEvents="none" style={styles.arcInner} />

        <KeyboardAvoidingView
          behavior={Platform.OS === 'ios' ? 'padding' : undefined}
          style={{ flex: 1 }}
        >
          <ScrollView
            contentContainerStyle={[
              styles.page,
              {
                paddingTop: insets.top + 2,
                paddingBottom: Math.max(insets.bottom, 14) + 16,
              },
            ]}
            keyboardShouldPersistTaps="handled"
            showsVerticalScrollIndicator={false}
          >
            <View style={styles.column}>
              {/* 撕纸页眉 */}
              <View style={styles.masthead}>
                <Image
                  source={TORN_EDGE}
                  style={styles.tornStrip}
                  resizeMode="stretch"
                  pointerEvents="none"
                />
                <View style={styles.mastheadRow}>
                  <View style={styles.brandSeal}>
                    <Text style={[styles.brandSealText, { fontFamily: serifFamily }]}>你</Text>
                  </View>
                  <Text style={[styles.brandName, { fontFamily: serifFamily }]}>唯一的你</Text>
                  <View style={{ flex: 1 }} />
                  <Text style={styles.brandMeta}>见字如面</Text>
                </View>
              </View>

              {/* 扉页题字 + 贴片小像 */}
              <View style={styles.hero}>
                <View style={styles.heroText}>
                  <Text style={[styles.eyebrow, { fontFamily: serifFamily }]}>写给她的信</Text>
                  <Text
                    style={[
                      styles.title,
                      { fontFamily: serifFamily },
                      isRegister ? styles.titleCompact : null,
                    ]}
                  >
                    你来了
                  </Text>
                  <View style={styles.inkUnderline} />
                  <Text style={[styles.lede, { fontFamily: serifFamily }]}>
                    有些话，只想说给你听。
                  </Text>
                </View>

                {isRegister ? null : (
                  <View style={styles.plateWrap}>
                    <View style={styles.plate}>
                      <Image source={PORTRAIT} style={styles.plateImg} resizeMode="cover" />
                    </View>
                    <View style={styles.tape} pointerEvents="none" />
                    <View style={styles.stamp} pointerEvents="none">
                      <Text style={[styles.stampText, { fontFamily: serifFamily }]}>在</Text>
                    </View>
                    <Text style={styles.plateCaption}>十四 · 窗边</Text>
                  </View>
                )}
              </View>

              {/* 硫酸纸信笺 */}
              <View style={styles.sheet}>
                <View style={styles.sheetHi} pointerEvents="none" />
                <View style={styles.sheetHead}>
                  <Text style={[styles.sheetTitle, { fontFamily: serifFamily }]}>信笺</Text>
                  <View style={styles.sheetRule} />
                  <Text style={styles.sheetNo}>第 01 封</Text>
                </View>

                {isRegister ? (
                  <>
                    <Field
                      label="她怎么称呼你"
                      serifFamily={serifFamily}
                      value={displayName}
                      onChangeText={(text) => {
                        setDisplayName(text);
                        if (error) setError(null);
                      }}
                      placeholder="她平时怎么叫你"
                      returnKeyType="next"
                    />
                    <Field
                      label="邮箱"
                      serifFamily={serifFamily}
                      value={email}
                      onChangeText={(text) => {
                        setEmail(text);
                        if (error) setError(null);
                      }}
                      placeholder="用来收她的信"
                      returnKeyType="next"
                    />
                  </>
                ) : null}
                <Field
                  label="账号"
                  serifFamily={serifFamily}
                  value={loginId}
                  onChangeText={(text) => {
                    setLoginId(text);
                    if (error) setError(null);
                  }}
                  placeholder="写下你的账号"
                  returnKeyType="next"
                />
                <Field
                  label="密码"
                  serifFamily={serifFamily}
                  secure
                  value={password}
                  onChangeText={(text) => {
                    setPassword(text);
                    if (error) setError(null);
                  }}
                  placeholder="写下你的密码"
                  returnKeyType="go"
                  onSubmitEditing={() => void onSubmit()}
                />

                {error ? (
                  <View style={styles.error}>
                    <Text style={styles.errorText}>{errorMessage(error)}</Text>
                  </View>
                ) : null}

                {offlineError ? (
                  <Pressable onPress={openServer} hitSlop={10} style={styles.offlineWrap}>
                    <Text style={styles.offlineLink}>连不上？换个地址</Text>
                  </Pressable>
                ) : null}

                <Pressable
                  onPress={() => void onSubmit()}
                  disabled={submitting}
                  accessibilityRole="button"
                  style={({ pressed }) => [
                    styles.primary,
                    {
                      backgroundColor: pressed ? cover.indigoFillHover : cover.indigoFill,
                      opacity: submitting ? 0.72 : 1,
                      transform: [{ translateY: pressed && !submitting ? 1 : 0 }],
                    },
                  ]}
                >
                  {submitting ? (
                    <ActivityIndicator size="small" color={cover.indigoInk} style={{ marginRight: 8 }} />
                  ) : null}
                  <Text style={styles.primaryText}>{submitLabel}</Text>
                  {!submitting ? (
                    <Ionicons
                      name="arrow-forward"
                      size={16}
                      color={cover.indigoInk}
                      style={{ marginLeft: 6 }}
                    />
                  ) : null}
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
                  <Text style={styles.switchText}>
                    {isRegister ? '已经有账号了，' : '还没有账号？'}
                    <Text style={{ color: cover.clayInk, fontWeight: '600' }}>
                      {isRegister ? '去登录' : '创建一个'}
                    </Text>
                  </Text>
                </Pressable>

                {retryAfter > 0 ? (
                  <Text style={styles.retryText}>{`请等待 ${retryAfter} 秒`}</Text>
                ) : null}
              </View>

              {/* 页脚 */}
              <View style={styles.footer}>
                <View style={styles.footerDot} />
                <Text style={styles.footerText}>只属于你 · 不对外可见 · 随时可以离开</Text>
              </View>
            </View>
          </ScrollView>
        </KeyboardAvoidingView>

        <Modal transparent visible={serverOpen} animationType="fade" onRequestClose={() => setServerOpen(false)}>
          <Pressable style={styles.serverBackdrop} onPress={() => setServerOpen(false)}>
            <Pressable style={styles.serverCard} onPress={(e) => e.stopPropagation()}>
              <View style={styles.serverHead}>
                <Text style={[styles.serverTitle, { fontFamily: serifFamily }]}>她的服务器</Text>
                <Pressable onPress={() => setServerOpen(false)} hitSlop={12}>
                  <Ionicons name="close" size={20} color={cover.graphite} />
                </Pressable>
              </View>
              <Text style={styles.serverDesc}>填你部署后端的地址。连上后，这台设备会记住它。</Text>
              <TextInput
                value={serverUrl}
                onChangeText={(text) => {
                  setServerUrl(text);
                  setServerMsg(null);
                }}
                placeholder="https://…"
                placeholderTextColor={cover.graphite}
                autoCapitalize="none"
                autoCorrect={false}
                style={[styles.serverInput, { color: cover.ink }]}
              />
              {serverMsg ? <Text style={styles.serverMsg}>{serverMsg}</Text> : null}
              <Pressable onPress={() => void saveServer()} disabled={serverBusy}>
                <View style={[styles.serverBtn, { opacity: serverBusy ? 0.6 : 1 }]}>
                  {serverBusy ? (
                    <ActivityIndicator color={cover.indigoInk} size="small" />
                  ) : (
                    <Text style={styles.serverBtnText}>连接</Text>
                  )}
                </View>
              </Pressable>
            </Pressable>
          </Pressable>
        </Modal>
      </View>
    </Screen>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: cover.paper, overflow: 'hidden' },
  grainWrap: { overflow: 'hidden' },
  grainRow: { flexDirection: 'row' },
  grainTile: { width: 360, height: 360 },
  page: { flexGrow: 1 },
  column: { width: '100%', maxWidth: 560, alignSelf: 'center' },

  arcOuter: {
    position: 'absolute',
    width: 330,
    height: 330,
    borderRadius: 165,
    borderWidth: 1,
    borderColor: cover.arc,
    left: -200,
    bottom: -60,
  },
  arcInner: {
    position: 'absolute',
    width: 210,
    height: 210,
    borderRadius: 105,
    borderWidth: 1,
    borderColor: cover.arc,
    left: -120,
    bottom: 42,
  },

  masthead: {
    height: 56,
    justifyContent: 'center',
  },
  tornStrip: {
    position: 'absolute',
    left: -10,
    right: -10,
    top: -6,
    height: 68,
  },
  mastheadRow: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingHorizontal: 22,
    gap: 9,
  },
  brandSeal: {
    width: 25,
    height: 25,
    borderWidth: 1,
    borderColor: cover.lineDraft,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: 'rgba(255,253,249,0.55)',
  },
  brandSealText: { fontSize: 13, color: cover.ink, lineHeight: 17 },
  brandName: { fontSize: 18, color: cover.ink, letterSpacing: 1.5, lineHeight: 24 },
  brandMeta: { fontSize: 11.5, color: cover.graphite, letterSpacing: 2 },

  hero: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    paddingHorizontal: 24,
    marginTop: 12,
  },
  heroText: { flex: 1, paddingTop: 16 },
  eyebrow: {
    fontSize: 13,
    color: cover.clayInk,
    letterSpacing: 2.5,
    lineHeight: 18,
  },
  title: {
    fontSize: 46,
    lineHeight: 56,
    color: cover.ink,
    letterSpacing: 1,
    marginTop: 6,
  },
  titleCompact: { fontSize: 36, lineHeight: 44 },
  inkUnderline: {
    width: 54,
    height: 3,
    borderRadius: 2,
    backgroundColor: cover.clay,
    opacity: 0.85,
    marginTop: 8,
    transform: [{ rotate: '-1.2deg' }],
  },
  lede: {
    fontSize: 15.5,
    lineHeight: 26,
    color: cover.ink2,
    letterSpacing: 0.6,
    marginTop: 12,
  },

  plateWrap: {
    width: 126,
    marginLeft: 10,
    alignItems: 'center',
    paddingTop: 4,
  },
  plate: {
    width: 122,
    padding: 5,
    backgroundColor: cover.paperBase,
    borderWidth: 1,
    borderColor: cover.hairline,
    shadowColor: '#2D2B27',
    shadowOpacity: 0.16,
    shadowRadius: 12,
    shadowOffset: { width: 0, height: 5 },
    elevation: 3,
    transform: [{ rotate: '2.4deg' }],
  },
  plateImg: {
    width: 112,
    height: 149,
    borderRadius: 1,
  },
  tape: {
    position: 'absolute',
    top: -7,
    left: 14,
    width: 44,
    height: 13,
    backgroundColor: cover.tape,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: cover.tapeEdge,
    transform: [{ rotate: '-7deg' }],
  },
  stamp: {
    position: 'absolute',
    right: -2,
    bottom: 28,
    width: 34,
    height: 34,
    borderWidth: 1.5,
    borderColor: cover.stampInk,
    backgroundColor: cover.stampFill,
    borderRadius: 2,
    alignItems: 'center',
    justifyContent: 'center',
    transform: [{ rotate: '-6deg' }],
    opacity: 0.94,
  },
  stampText: { fontSize: 17, lineHeight: 22, color: cover.stampInk },
  plateCaption: {
    fontSize: 11,
    color: cover.graphite,
    letterSpacing: 0.6,
    marginTop: 11,
  },

  sheet: {
    marginTop: 20,
    marginHorizontal: 20,
    paddingHorizontal: 20,
    paddingTop: 16,
    paddingBottom: 18,
    backgroundColor: cover.vellum,
    borderWidth: 1,
    borderColor: cover.vellumEdge,
    borderBottomColor: cover.vellumEdgeBottom,
    borderRadius: 3,
    shadowColor: '#2D2B27',
    shadowOpacity: 0.10,
    shadowRadius: 10,
    shadowOffset: { width: 0, height: 4 },
    elevation: 2,
  },
  sheetHi: {
    position: 'absolute',
    top: 0,
    left: 1,
    right: 1,
    height: 1,
    backgroundColor: cover.vellumHi,
  },
  sheetHead: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    marginBottom: 12,
  },
  sheetTitle: { fontSize: 14, color: cover.clayInk, letterSpacing: 4, lineHeight: 20 },
  sheetRule: { flex: 1, height: StyleSheet.hairlineWidth, backgroundColor: cover.hairline },
  sheetNo: { fontSize: 11, color: cover.graphite, letterSpacing: 1 },

  field: { marginBottom: 13 },
  fieldLabel: {
    fontSize: 12.5,
    lineHeight: 18,
    color: cover.pencil,
    letterSpacing: 0.8,
    marginBottom: 2,
  },
  inputRow: {
    flexDirection: 'row',
    alignItems: 'center',
    height: 42,
  },
  input: {
    flex: 1,
    height: '100%',
    paddingVertical: 0,
    paddingHorizontal: 0,
    fontSize: 16,
  },
  inputLineSlot: { height: 2, justifyContent: 'center' },
  inputLine: { height: 1, backgroundColor: cover.rule },
  inputLineFocus: { height: 2, backgroundColor: cover.indigoInk },

  error: {
    borderLeftWidth: 2,
    borderLeftColor: cover.clayInk,
    paddingLeft: 9,
    marginTop: 2,
    justifyContent: 'center',
  },
  errorText: { fontSize: 12.5, lineHeight: 19, color: cover.clayInk },
  offlineWrap: { alignSelf: 'center', marginTop: 8, paddingVertical: 4 },
  offlineLink: {
    fontSize: 12.5,
    color: cover.clayInk,
    textDecorationLine: 'underline',
    letterSpacing: 0.3,
  },

  primary: {
    marginTop: 18,
    height: 48,
    borderRadius: 5,
    borderWidth: 1,
    borderColor: cover.indigoInk,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
  },
  primaryText: {
    color: cover.ink,
    fontSize: 16,
    fontWeight: '600',
    letterSpacing: 2,
  },
  switchWrap: { marginTop: 13, alignSelf: 'center', paddingVertical: 5 },
  switchText: { fontSize: 12.5, color: cover.graphite, letterSpacing: 0.3 },
  retryText: {
    fontSize: 12.5,
    color: cover.graphite,
    textAlign: 'center',
    marginTop: 8,
  },

  footer: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 6,
    marginTop: 16,
    paddingHorizontal: 20,
  },
  footerDot: {
    width: 3.5,
    height: 3.5,
    borderRadius: 2,
    backgroundColor: cover.mossInk,
    opacity: 0.8,
  },
  footerText: { fontSize: 11, color: cover.graphite, letterSpacing: 0.4 },

  serverBackdrop: {
    flex: 1,
    justifyContent: 'center',
    paddingHorizontal: space.lg,
    backgroundColor: cover.overlay,
  },
  serverCard: {
    borderRadius: 4,
    borderWidth: 1,
    borderColor: cover.hairline,
    backgroundColor: cover.paperBase,
    padding: space.xl,
    shadowColor: '#2D2B27',
    shadowOpacity: 0.35,
    shadowRadius: 16,
    shadowOffset: { width: 0, height: 6 },
    elevation: 4,
  },
  serverHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  serverTitle: { fontSize: 20, lineHeight: 28, color: cover.ink },
  serverDesc: { fontSize: 12.5, lineHeight: 20, color: cover.graphite, marginTop: 6 },
  serverInput: {
    marginTop: 14,
    height: 44,
    borderBottomWidth: 1,
    borderBottomColor: cover.rule,
    paddingHorizontal: 0,
    fontSize: 15,
  },
  serverMsg: { fontSize: 12.5, color: cover.clayInk, marginTop: 8 },
  serverBtn: {
    marginTop: 16,
    height: 46,
    borderRadius: 5,
    borderWidth: 1,
    borderColor: cover.indigoInk,
    backgroundColor: cover.indigoFill,
    alignItems: 'center',
    justifyContent: 'center',
  },
  serverBtnText: { color: cover.ink, fontSize: 15, fontWeight: '600', letterSpacing: 1.5 },
});