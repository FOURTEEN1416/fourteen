/**
 * 协议页（具名导出 ConsentScreen）：三段本地摘要 + 勾选 + 同意/退出。
 * 同意动作走 store.finishConsent()，不自己 fetch。
 */

import React, { useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { useApp } from '../../store/appStore';
import { Card, Screen, SectionLabel } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';
import { SubmitButton, TextAction } from './controls';

const SECTIONS: Array<{ title: string; body: string }> = [
  {
    title: '数据用途',
    body: '为提供角色陪伴、记忆与消息同步，你与角色的对话内容、角色偏好和互动记录会保存在你本人的账号下。这些数据只用于为你提供服务，不会另作他用。',
  },
  {
    title: '记忆与隐私',
    body: '记忆按你的账号严格隔离，长期记忆用于让角色记得你的偏好与过往经历。App 内不展示账号角色、权限或管理入口，他人无法访问你的记忆与对话。',
  },
  {
    title: '退出与删除',
    body: '你可以随时退出登录；退出后，这台设备上的会话缓存会被清除。服务器上的记忆会保留，直到你在服务器上删除账号。',
  },
];

export function ConsentScreen() {
  const { theme, type } = useTheme();
  const finishConsent = useApp((s) => s.finishConsent);
  const logout = useApp((s) => s.logout);

  const [agreed, setAgreed] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const onAccept = async () => {
    if (!agreed || submitting) return;
    setSubmitting(true);
    setError(null);
    try {
      await finishConsent();
    } catch (err) {
      const e = err as { message?: string } | null;
      setError(e?.message || '协议确认失败，请稍后再试');
    } finally {
      setSubmitting(false);
    }
  };

  const onLogout = async () => {
    if (submitting) return;
    await logout();
  };

  return (
    <Screen scroll>
      <Text style={[type.title, { color: theme.text }]}>用户协议与隐私</Text>
      <Text style={[type.meta, { color: theme.textDim, marginTop: space.sm }]}>
        进入前请阅读并确认以下摘要
      </Text>

      <Card style={{ marginTop: space.lg }}>
        {SECTIONS.map((section, index) => (
          <View key={section.title} style={index < SECTIONS.length - 1 ? styles.section : undefined}>
            <SectionLabel text={section.title} />
            <Text style={[type.body, { color: theme.text }]}>{section.body}</Text>
          </View>
        ))}
      </Card>

      <Pressable
        style={styles.checkRow}
        onPress={() => setAgreed((v) => !v)}
        hitSlop={8}
        disabled={submitting}
      >
        <View
          style={[
            styles.box,
            {
              borderColor: agreed ? theme.accent : theme.hair,
              backgroundColor: agreed ? theme.accentSoft : 'transparent',
            },
          ]}
        >
          {agreed ? <Ionicons name="checkmark" size={14} color={theme.accent} /> : null}
        </View>
        <Text style={[type.body, { color: theme.text, flex: 1 }]}>我已阅读并同意上述内容</Text>
      </Pressable>

      {error ? (
        <Text style={[type.meta, { color: theme.danger, marginTop: space.md }]}>{error}</Text>
      ) : null}

      <View style={{ marginTop: space.lg }}>
        <SubmitButton
          label="同意并进入"
          loading={submitting}
          disabled={!agreed}
          onPress={onAccept}
        />
      </View>

      <View style={styles.logoutRow}>
        <TextAction label="退出登录" onPress={onLogout} danger />
      </View>
    </Screen>
  );
}

const styles = StyleSheet.create({
  section: { marginBottom: space.md },
  checkRow: { flexDirection: 'row', alignItems: 'center', gap: space.sm, marginTop: space.lg },
  box: {
    width: 22,
    height: 22,
    borderRadius: radius.sm,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  logoutRow: { alignItems: 'center', marginTop: space.lg },
});
