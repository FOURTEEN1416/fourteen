/**
 * 根组件：Provider 链 + 登录门 + 离线横幅 + 应用锁 + 错误上报。
 * 业务全部在 src/features/*；这里只接全局基础设施。
 */

import { QueryClientProvider } from '@tanstack/react-query';
import { StatusBar } from 'expo-status-bar';
import React, { useEffect, useRef, useState } from 'react';
import {
  AppState,
  Platform,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { SafeAreaProvider } from 'react-native-safe-area-context';

import { queryClient } from './api/queryClient';
import { setAuthLostHandler } from './api/client';
import {
  authenticateBiometric,
  biometricAvailable,
  isLockEnabled,
  lockGateView,
  verifyPin,
} from './lib/appLock';
import { useDynamicFontScale } from './lib/a11y';
import { installErrorReporting } from './lib/errorReporter';
import { bindDevice, configureHandler, syncUnreadBadge, unbindDevice } from './lib/notifications';
import { syncDeviceContextIfAllowed } from './lib/deviceContextReporter';
import { PortraitProvider } from './lib/portrait';
import { pullAndMergeAvatars, pullAndMergePrefs } from './lib/syncPrefs';
import { Routes } from './navigation/routes';
import { PetOverlay } from './features/pet/PetOverlay';
import { useApp, type SessionStatus } from './store/appStore';
import { ThemeProvider, useTheme } from './theme/ThemeProvider';

function Shell() {
  const { theme, type } = useTheme();
  const status = useApp((s) => s.status);
  const start = useApp((s) => s.start);
  const setStatus = useApp((s) => s.setStatus);
  const lastSyncAt = useApp((s) => s.lastSyncAt);
  const features = useApp((s) => s.features);
  const settings = useApp((s) => s.settings);

  // 通知 handler + 全局错误上报（幂等安装，保留原有 handler 链）
  useEffect(() => {
    configureHandler();
    installErrorReporting();
  }, []);

  // Web 预览与真机保持一致：去掉浏览器焦点框、滚动条和点击高亮
  useEffect(() => {
    if (Platform.OS !== 'web' || typeof document === 'undefined') return;
    const id = 'agf-wechat-web-base';
    if (document.getElementById(id)) return;
    const style = document.createElement('style');
    style.id = id;
    style.textContent = `
      html, body, #root { height: 100%; margin: 0; }
      * { -webkit-tap-highlight-color: transparent; }
      *:focus, *:focus-visible { outline: none !important; }
      input, textarea, button { font-family: inherit; }
      ::-webkit-scrollbar { width: 0 !important; height: 0 !important; }
      ::selection { background: rgba(7, 193, 96, 0.18); }
    `;
    document.head.appendChild(style);
  }, []);

  // Web 底色跟随主题；根容器与屏底色一致，不留硬编码灰底。
  useEffect(() => {
    if (Platform.OS !== 'web' || typeof document === 'undefined') return;
    document.body.style.backgroundColor = theme.bg;
    const root = document.getElementById('root');
    if (root) root.style.backgroundColor = theme.bg;
  }, [theme.bg]);

  useEffect(() => {
    setAuthLostHandler(() => setStatus('login'));
    void start();
  }, [setAuthLostHandler, start, setStatus]);

  useEffect(() => {
    if (status === 'ready') {
      void bindDevice({ pushEnabled: features.push && settings.notifications_enabled });
      // 拉齐远端会话偏好 / 头像映射；未读数同步系统角标
      void pullAndMergePrefs().catch(() => undefined);
      void pullAndMergeAvatars().catch(() => undefined);
      void syncUnreadBadge().catch(() => undefined);
    } else if (status === 'login') {
      void unbindDevice();
    }
  }, [status, features.push, settings.notifications_enabled]);

  // 设备感知：就绪态同步一次；回前台按当前开关自动同步（全关时 reporter 不上报）
  useEffect(() => {
    if (status !== 'ready') return;
    void syncDeviceContextIfAllowed().catch(() => undefined);
    const sub = AppState.addEventListener('change', (next) => {
      if (next === 'active') void syncDeviceContextIfAllowed().catch(() => undefined);
    });
    return () => sub.remove();
  }, [status]);

  // 跨端偏好 / 头像：回前台（间隔 ≥5s）增量拉齐；pullAndMergePrefs 内部先 flush outbox。
  const lastForegroundSyncRef = useRef(0);
  useEffect(() => {
    if (status !== 'ready') return undefined;
    const THROTTLE_MS = 5_000;
    let alive = true;
    const syncOnForeground = () => {
      const now = Date.now();
      if (now - lastForegroundSyncRef.current < THROTTLE_MS) return;
      lastForegroundSyncRef.current = now;
      void (async () => {
        await pullAndMergePrefs().catch(() => undefined);
        if (!alive) return;
        await pullAndMergeAvatars().catch(() => undefined);
      })();
    };
    const sub = AppState.addEventListener('change', (next) => {
      if (next === 'active') syncOnForeground();
    });
    return () => {
      alive = false;
      sub.remove();
    };
  }, [status]);

  const minutesAgo = Math.max(0, Math.round((Date.now() - lastSyncAt) / 60000));

  return (
    <View style={[styles.root, { backgroundColor: theme.bg }]}>
      <StatusBar style="dark" />
      {status === 'offline' ? (
        <View style={[styles.banner, { backgroundColor: theme.surfaceAlt, borderColor: theme.hair }]}>
          <Text style={[type.meta, { color: theme.textDim }]}>
            {`离线 · 数据 ${minutesAgo} 分钟前`}
          </Text>
        </View>
      ) : null}
      <LockGate status={status}>
        <Routes status={status} />
        {(status === 'ready' || status === 'offline') ? <PetOverlay /> : null}
      </LockGate>
    </View>
  );
}

type GatePhase = 'checking' | 'locked' | 'unlocked';

/** 回前台宽限期：离开不到这个时长就不上锁（权限弹窗、短暂切换不打断） */
const LOCK_GRACE_MS = 60_000;

/**
 * 应用锁门：仅在 ready 态生效。
 * 生物识别优先；无硬件 / 未 enrolled / 失败时回退 6 位 PIN。
 * 回前台重新上锁；锁开关与 PIN 设置入口由设置页主控接线（见交付报告）。
 */
function LockGate({ status, children }: { status: SessionStatus; children: React.ReactNode }) {
  const { theme, type } = useTheme();
  const [phase, setPhase] = useState<GatePhase>('checking');
  const [pin, setPin] = useState('');
  const [error, setError] = useState('');
  const unlockedRef = useRef(false);
  /** 应用锁是否开启（未开启时回前台绝不上锁） */
  const enabledRef = useRef(false);
  /** 最近一次进入后台的时刻，用于宽限期判断 */
  const backgroundAtRef = useRef(0);

  useEffect(() => {
    if (status !== 'ready') {
      // 登录 / 协议 / 启动阶段不经过应用锁：否则 checking 空 View 会挡住登录页。
      unlockedRef.current = true;
      setPhase('unlocked');
      return;
    }
    let cancelled = false;
    void (async () => {
      const enabled = await isLockEnabled();
      if (cancelled) return;
      enabledRef.current = enabled;
      if (!enabled) {
        unlockedRef.current = true;
        setPhase('unlocked');
        return;
      }
      if (await biometricAvailable()) {
        const result = await authenticateBiometric();
        if (cancelled) return;
        if (result.status === 'success') {
          unlockedRef.current = true;
          setPhase('unlocked');
          return;
        }
      }
      setPhase('locked');
    })();
    return () => {
      cancelled = true;
    };
  }, [status]);

  /**
   * 回前台重新验证（Web 无前后台切换，跳过）。
   *
   * 两道闸，避免「被打断就锁死」：
   * 1) 应用锁没开就直接放行——权限弹窗、来电、切一下别的应用都不该让用户撞锁屏；
   * 2) 开了锁也有 60s 宽限期——系统权限对话框、短暂切后台（例如进通话申请麦克风）
   *    都不会触发上锁，真正离开一段时间回来才要重新验证。
   */
  useEffect(() => {
    if (Platform.OS === 'web') return;
    const sub = AppState.addEventListener('change', (next) => {
      if (next === 'background' || next === 'inactive') {
        if (backgroundAtRef.current === 0) backgroundAtRef.current = Date.now();
        return;
      }
      if (next !== 'active') return;
      const awayFor = backgroundAtRef.current ? Date.now() - backgroundAtRef.current : 0;
      backgroundAtRef.current = 0;
      if (!enabledRef.current) return;
      if (!unlockedRef.current) return;
      if (awayFor < LOCK_GRACE_MS) return;
      unlockedRef.current = false;
      setPhase('locked');
      setPin('');
      setError('');
    });
    return () => sub.remove();
  }, []);

  const onPinConfirm = async () => {
    const ok = await verifyPin(pin);
    if (ok) {
      unlockedRef.current = true;
      setPhase('unlocked');
      setError('');
      setPin('');
    } else {
      setError('PIN 不对，再试一次');
      setPin('');
    }
  };

  const gate = lockGateView(status, phase);
  if (gate === 'checking') {
    return <View style={[styles.root, { backgroundColor: theme.bg }]} />;
  }

  if (gate === 'locked') {
    return (
      <View style={[styles.root, styles.lockWrap, { backgroundColor: theme.bg }]}>
        <Text style={[type.body, { color: theme.text, marginBottom: 8 }]}>请解锁「唯一的你」</Text>
        <TextInput
          value={pin}
          onChangeText={setPin}
          keyboardType="numeric"
          secureTextEntry
          maxLength={6}
          accessibilityLabel="PIN 输入框"
          style={[styles.pinInput, { borderColor: theme.line, color: theme.text }]}
          placeholder="6 位数字 PIN"
          placeholderTextColor={theme.text3}
        />
        <Pressable
          onPress={() => void onPinConfirm()}
          accessibilityRole="button"
          accessibilityLabel="解锁"
          style={[styles.pinButton, { borderColor: theme.accent }]}
        >
          <Text style={[type.body, { color: theme.accent }]}>解锁</Text>
        </Pressable>
        {error ? (
          <Text style={[type.meta, { color: theme.danger, marginTop: 8 }]}>{error}</Text>
        ) : null}
      </View>
    );
  }

  return <>{children}</>;
}

export default function App() {
  return (
    <SafeAreaProvider>
      <QueryClientProvider client={queryClient}>
        <AppThemeGate />
      </QueryClientProvider>
    </SafeAreaProvider>
  );
}

function AppThemeGate() {
  const settings = useApp((s) => s.settings);
  const systemScale = useDynamicFontScale();
  return (
    <ThemeProvider name={settings.theme} fontScale={settings.font_scale * systemScale}>
      <PortraitProvider>
        <Shell />
      </PortraitProvider>
    </ThemeProvider>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  banner: { paddingVertical: 6, paddingHorizontal: 16, borderBottomWidth: 0.5, alignItems: 'center' },
  lockWrap: { alignItems: 'center', justifyContent: 'center', paddingHorizontal: 32 },
  pinInput: {
    width: 200,
    height: 44,
    borderWidth: 0.5,
    borderRadius: 4,
    paddingHorizontal: 12,
    fontSize: 16,
    marginBottom: 12,
  },
  pinButton: {
    height: 38,
    minWidth: 96,
    borderWidth: 1,
    borderRadius: 4,
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 16,
  },
});
