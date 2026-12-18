/**
 * 角色卡分享（P2-9）：系统分享角色卡文本 + 导出链接；卡片内容从服务端导出接口读取。
 *
 * - 分享走 RN 内置 `Share.share`，无新原生依赖；
 * - 导出接口：GET /api/app/v1/characters/{cid}/card/export；
 * - 复制走 RN 内置 `Clipboard`。
 */

import { Clipboard, Share } from 'react-native';

import { getBaseUrl, request } from '../api/client';

const V1 = '/api/app/v1';

export interface ShareCharacter {
  id: string;
  name: string;
  summary?: string;
}

/** 拼接分享文案与导出链接（纯函数，便于测试）。 */
export function buildSharePayload(character: ShareCharacter): { message: string; url: string } {
  const url = `${getBaseUrl()}${V1}/characters/${encodeURIComponent(character.id)}/card/export`;
  const intro = character.summary ? `\n${character.summary}` : '';
  const message = `来认识一下 ${character.name}${intro}\n角色卡：${url}`;
  return { message, url };
}

export type ShareOutcome =
  | { shared: boolean; dismissed: boolean; error?: never }
  | { shared: boolean; dismissed: boolean; error: string };

/** 调起系统分享面板；用户取消 / 报错均返回结构化结果，不抛异常。 */
export async function shareCharacterCard(character: ShareCharacter): Promise<ShareOutcome> {
  try {
    const { message, url } = buildSharePayload(character);
    const res = await Share.share({ message, url });
    return { shared: res.action === Share.sharedAction, dismissed: res.action === Share.dismissedAction };
  } catch (err) {
    return { shared: false, dismissed: false, error: err instanceof Error ? err.message : String(err) };
  }
}

/** 读取角色卡导出内容（chara_card JSON / 文本，以服务端返回为准）。 */
export async function fetchCardExport(cid: string): Promise<Record<string, unknown>> {
  return request<Record<string, unknown>>(
    `${V1}/characters/${encodeURIComponent(cid)}/card/export`,
  );
}

/** 复制文本到剪贴板；返回是否成功。 */
export async function copyText(text: string): Promise<boolean> {
  try {
    Clipboard.setString(text);
    return true;
  } catch {
    return false;
  }
}
