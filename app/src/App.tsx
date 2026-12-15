/**
 * 根组件（冻结）：Provider 链 + 登录门 + 离线横幅。
 * 业务全部在 src/features/*；这里不写业务。
 */

import { QueryClientProvider } from '@tanstack/react-query';
import { StatusBar } from 'expo-status-bar';
import React, { useEffect } from 'react';
import { Platform, StyleSheet, Text, View } from 'react-native';
import { SafeAreaProvider } from 'react-native-safe-area-context';

import { queryClient } from './api/queryClient';
import { setAuthLostHandler } from './api/client';
import { bindDevice, configureHandler, unbindDevice } from './lib/notifications';
import { PortraitProvider } from './lib/portrait';
import { Routes } from './navigation/routes';
import { useApp } from './store/appStore';
import { ThemeProvider, useTheme } from './theme/ThemeProvider';

function Shell() {
  const { theme, type } = useTheme();
  const status = useApp((s) => s.status);
  const start = useApp((s) => s.start);
  const setStatus = useApp((s) => s.setStatus);
  const lastSyncAt = useApp((s) => s.lastSyncAt);
  const features = useApp((s) => s.features);
  const settings = useApp((s) => s.settings);

  useEffect(() => {
    configureHandler();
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
    } else if (status === 'login') {
      void unbindDevice();
    }
  }, [status, features.push, settings.notifications_enabled]);

  const minutesAgo = Math.max(0, Math.round((Date.now() - lastSyncAt) / 60000));

  return (
    <View style={[styles.root, { backgroundColor: theme.bg }]}>
      <StatusBar style={theme.name === 'ink' ? 'light' : 'dark'} />
      {status === 'offline' ? (
        <View style={[styles.banner, { backgroundColor: theme.surfaceAlt, borderColor: theme.hair }]}>
          <Text style={[type.meta, { color: theme.textDim }]}>
            {`离线 · 数据 ${minutesAgo} 分钟前`}
          </Text>
        </View>
      ) : null}
      <Routes status={status} />
    </View>
  );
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
  return (
    <ThemeProvider name={settings.theme} fontScale={settings.font_scale}>
      <PortraitProvider>
        <Shell />
      </PortraitProvider>
    </ThemeProvider>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  banner: { paddingVertical: 6, paddingHorizontal: 16, borderBottomWidth: 0.5, alignItems: 'center' },
});
