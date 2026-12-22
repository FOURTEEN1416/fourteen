/**
 * 端侧 DSH 引擎控制台（2.1.0）：runtime 安装/启停、状态探测、重任务流式结果、审批与取消；
 * 另附无障碍设备操控自检（读屏/返回/打开设置）。
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  NativeEventEmitter, NativeModules, Pressable, ScrollView, StyleSheet, Text, TextInput, View,
} from 'react-native';
import { AppBar, PrimaryButton, Screen, SectionLabel } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

type EngineModule = Record<string, (...args: any[]) => Promise<any>> | undefined;
const ENGINE = NativeModules.DshEngine as EngineModule;
const SESSION_ID = 'engine-console';

type Status = { state: string; endpoint?: string | null; runtimeInstalled?: boolean; reason?: string | null; version?: string };
type Approval = { id: string; title: string; summary: string };
type Payload = {
  approval_id?: string; title?: string; summary?: string; text?: string;
  tool?: string; status?: string; code?: string; message?: string;
};
type Log = { id: number; text: string };

export default function DshEngineScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const [status, setStatus] = useState<Status>({ state: 'unknown' });
  const [logs, setLogs] = useState<Log[]>([]);
  const [task, setTask] = useState('列出下载目录最大文件');
  const [approval, setApproval] = useState<Approval | null>(null);
  const [busy, setBusy] = useState('');
  const seq = useRef(0);

  const append = useCallback((text: string) => {
    seq.current += 1;
    setLogs((prev) => [{ id: seq.current, text }, ...prev].slice(0, 60));
  }, []);

  const refresh = useCallback(async () => {
    if (!ENGINE?.status) return setStatus({ state: 'unavailable', reason: '原生模块未注册（请安装最新 APK）' });
    try { setStatus((await ENGINE.status()) as Status); }
    catch (e: any) { setStatus({ state: 'failed', reason: String(e?.message || e) }); }
  }, []);

  useEffect(() => {
    refresh();
    if (!ENGINE) return undefined;
    const sub = new NativeEventEmitter(NativeModules.DshEngine as any).addListener('dsh-engine-events', (ev: any) => {
      if (ev.taskId !== SESSION_ID) return;
      let payload: Payload = {};
      try { payload = JSON.parse(ev.payloadJson || '{}'); } catch { payload = {}; }
      const text = payload.text ?? '';
      if (ev.type === 'delta') append(`流式: ${text}`);
      else if (ev.type === 'tool') append(`工具 ${payload.tool || ''} ${payload.status || ''}`);
      else if (ev.type === 'approval') {
        setApproval({ id: payload.approval_id || ev.approvalId || '', title: payload.title || '需要确认', summary: payload.summary || '' });
        append(`等待审批: ${payload.summary || payload.approval_id || ''}`);
      } else if (ev.type === 'done') { setApproval(null); append(`完成: ${text}`); }
      else if (ev.type === 'error') { setApproval(null); append(`错误[${payload.code || ''}]: ${payload.message || ''}`); }
    });
    return () => sub.remove();
  }, [append, refresh]);

  const run = useCallback(async (name: string, fn: () => Promise<any>) => {
    if (!ENGINE) return null;
    setBusy(name);
    try {
      const res = await fn();
      append(`${name}: ${res?.ok === false ? res?.error || 'failed' : JSON.stringify(res).slice(0, 220)}`);
      return res;
    } catch (e: any) { append(`${name} 失败: ${e?.message || e}`); return null; }
    finally { setBusy(''); }
  }, [append]);

  const install = useCallback(async () => {
    await run('installRuntime', () => ENGINE!.installRuntime());
    await run('start', () => ENGINE!.start());
    await refresh();
  }, [refresh, run]);

  const submit = useCallback(async () => {
    const text = task.trim();
    if (!text) return;
    setApproval(null);
    append(`发送任务: ${text}`);
    await run('submit', () => ENGINE!.submit({ sessionId: SESSION_ID, text }));
  }, [append, run, task]);

  const decide = useCallback(async (d: 'approve' | 'reject') => {
    if (!ENGINE || !approval) return;
    await run(d, () => ENGINE!.approve(SESSION_ID, approval.id, d));
    setApproval(null);
  }, [approval, run]);

  const pill = status.state === 'ready' ? theme.success : status.state === 'failed' ? theme.danger : theme.text3;

  return (
    <Screen>
      <AppBar title="端侧引擎" onBack={onBack} />
      <ScrollView contentContainerStyle={{ padding: space.lg, paddingBottom: 48 }}>
        <SectionLabel text="DSH 运行时" />
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          <Text style={[type.body, { color: pill, fontWeight: '700' }]}>状态：{status.state}</Text>
          <Text style={[type.meta, { color: theme.text3, marginTop: 4 }]}>
            运行时：{status.runtimeInstalled ? '已安装' : '未安装'} · {status.version || '-'}
          </Text>
          {status.endpoint ? <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>{status.endpoint}</Text> : null}
          {status.reason ? <Text style={[type.meta, { color: theme.text3, marginTop: 4 }]}>{status.reason}</Text> : null}
          <View style={styles.row}>
            <PrimaryButton label={busy === 'installRuntime' ? '解压中…' : '安装运行时'} onPress={install} disabled={!!busy} />
            <View style={{ width: 8 }} />
            <PrimaryButton label="刷新" onPress={refresh} disabled={!!busy} />
          </View>
          <View style={styles.row}>
            <PrimaryButton label="停止" onPress={async () => { const s = await run('stop', () => ENGINE!.stop()); if (s) setStatus(s); }} disabled={!!busy} />
            <View style={{ width: 8 }} />
            <PrimaryButton label="设备操控自检" onPress={async () => {
              const r = await run('screen', () => ENGINE!.screen());
              if (r) append(`读屏节点数: ${(r.detail?.nodes || []).length} 包=${r.detail?.package || ''}`);
            }} disabled={!!busy} />
          </View>
        </View>

        <SectionLabel text="重任务" />
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          <TextInput
            value={task} onChangeText={setTask} placeholder="例如：列出下载目录最大文件 / 整理下载文件 / 写一个脚本"
            placeholderTextColor={theme.text3}
            style={[styles.input, type.body, { color: theme.text, borderColor: theme.line, backgroundColor: theme.bg }]} multiline
          />
          <View style={styles.chips}>
            {['列出下载目录最大文件', '整理下载文件', '写一个脚本'].map((t) => (
              <Pressable key={t} onPress={() => setTask(t)} style={[styles.chip, { borderColor: theme.line, backgroundColor: theme.bg }]}>
                <Text style={[type.meta, { color: theme.text2 }]}>{t}</Text>
              </Pressable>
            ))}
          </View>
          <View style={styles.row}>
            <PrimaryButton label={busy === 'submit' ? '提交中…' : '发送任务'} onPress={submit} disabled={!!busy} />
            <View style={{ width: 8 }} />
            <PrimaryButton label="取消" onPress={() => run('cancel', () => ENGINE!.cancel(SESSION_ID))} disabled={!!busy} />
          </View>
        </View>

        {approval ? (
          <View style={[styles.approval, { backgroundColor: theme.surface, borderColor: theme.warning }]}>
            <Text style={[type.body, { color: theme.text, fontWeight: '700' }]}>{approval.title}</Text>
            <Text style={[type.meta, { color: theme.text2, marginTop: 4 }]}>{approval.summary}</Text>
            <View style={styles.row}>
              <PrimaryButton label="批准" onPress={() => decide('approve')} disabled={!!busy} />
              <View style={{ width: 8 }} />
              <PrimaryButton label="拒绝" onPress={() => decide('reject')} disabled={!!busy} />
            </View>
          </View>
        ) : null}

        <SectionLabel text="事件日志" />
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          {logs.length === 0 ? <Text style={[type.meta, { color: theme.text3 }]}>暂无事件</Text> : logs.map((l) => (
            <Text key={l.id} style={[type.meta, { color: theme.text2, marginBottom: 4 }]}>{l.text}</Text>
          ))}
        </View>
      </ScrollView>
    </Screen>
  );
}

const styles = StyleSheet.create({
  card: { borderWidth: StyleSheet.hairlineWidth, borderRadius: radius.lg, padding: space.md, marginBottom: space.md },
  row: { flexDirection: 'row', alignItems: 'center', marginTop: space.sm, flexWrap: 'wrap', gap: 8 },
  input: { borderWidth: StyleSheet.hairlineWidth, borderRadius: radius.md, padding: space.sm, minHeight: 64 },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginTop: space.sm },
  chip: { borderWidth: StyleSheet.hairlineWidth, borderRadius: 999, paddingHorizontal: 10, paddingVertical: 5 },
  approval: { borderWidth: 1.5, borderRadius: radius.lg, padding: space.md, marginBottom: space.md },
});
