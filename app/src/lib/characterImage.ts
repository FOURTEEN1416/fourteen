/**
 * 角色无脸生活场景映射（契约 §10）。
 *
 * 1.3.0 起默认 UI 不再嵌入任何真人脸素材；这里只保留无脸场景图（life-*）。
 * Metro 不支持变量拼接 require，这里用「对象映射 + 静态字面量 require」把磁盘上
 * 已存在的场景图逐一写死；未收录的键返回 null，由调用方走信息卡占位。
 */

import type { ImageSourcePropType } from 'react-native';

import type { CharacterPhotoKey } from '../shared/contracts';

/** 角色素材键（与 contracts.CharacterPhotoKey 同源，避免两套字面量漂移） */
export type CharacterImageKind = CharacterPhotoKey;

/** 运行时 id → 素材目录名别名 */
const ALIAS: Record<string, string> = {
  default: 'shisi',
  shisi: 'shisi',
  alan: 'alan',
  xiaoman: 'xiaoman',
};

/** 静态场景表：只收录无脸生活场景（life-*），真人脸素材不再 require / 不进入包体。 */
const IMAGES: Record<string, Partial<Record<CharacterImageKind, ImageSourcePropType>>> = {
  shisi: {
    'life-tomato': require('../../assets/characters/shisi/life-tomato.jpg'),
    'life-desk': require('../../assets/characters/shisi/life-desk.jpg'),
    'life-dusk': require('../../assets/characters/shisi/life-dusk.jpg'),
  },
};

/**
 * 取某个角色的无脸场景图。别名 `default` 解析到 `shisi`；
 * 未收录的角色或素材键返回 `null`，由调用方走信息卡占位。
 */
export function characterImage(id: string, kind: CharacterImageKind): ImageSourcePropType | null {
  const resolved = ALIAS[id] ?? id;
  return IMAGES[resolved]?.[kind] ?? null;
}
