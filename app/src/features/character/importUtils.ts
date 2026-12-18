/**
 * 导入链路的本地解析与选文件工具：复用现有 DocumentPicker / file-system 用法，
 * 聊天记录复刻与角色卡导入共用。
 */

import * as DocumentPicker from 'expo-document-picker';
import { File } from 'expo-file-system';

/** 解析导出的聊天记录 JSON：数组 / {messages|items|data} 结构均可。 */
export function parseMessages(raw: string): unknown[] {
  const text = raw.trim();
  if (!text) throw new Error('先选或粘一段聊天记录');
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    throw new Error('JSON 格式不对，核对一下');
  }
  if (Array.isArray(parsed)) return parsed;
  if (parsed && typeof parsed === 'object') {
    const obj = parsed as Record<string, unknown>;
    const list = obj.messages ?? obj.items ?? obj.data;
    if (Array.isArray(list)) return list;
  }
  throw new Error('没找到消息列表');
}

/** 顿号 / 逗号 / 换行分隔 → 去空字符串数组。 */
export function splitList(text: string): string[] {
  return text
    .split(/[\n、，,]/)
    .map((s) => s.trim())
    .filter(Boolean);
}

/** 每行一句 → 去空数组（「她会怎么说」用）。 */
export function splitLines(text: string): string[] {
  return text
    .split(/\n/)
    .map((s) => s.trim())
    .filter(Boolean);
}

/** 选一个本地文件并读成文本（.json / .txt）；用户取消返回 null。 */
export async function pickJsonText(): Promise<{ text: string; name: string } | null> {
  const res = await DocumentPicker.getDocumentAsync({
    type: ['application/json', 'text/plain', '*/*'],
    copyToCacheDirectory: true,
    multiple: false,
  });
  if (res.canceled || !res.assets?.length) return null;
  const asset = res.assets[0];
  const webFile = (asset as unknown as { file?: { text: () => Promise<string> } }).file;
  const text = webFile?.text ? await webFile.text() : await new File(asset.uri).text();
  return { text, name: asset.name || '' };
}
