/**
 * Live2D-like 分层资产静态映射（Metro 必须字面量 require）。
 *
 * 由 `app/scripts/build_live2d_layers.py` 生成 PNG；本文件集中登记路径，
 * 组件只从这里取素材，不散落 require。缺层（如 ornament）回退空，渲染跳过。
 */

import type { ImageSourcePropType } from 'react-native';

import type { PetCharacter, PetState } from './petLogic';
import type { LayerId } from './live2dLogic';

type StateLayerMap = Partial<Record<LayerId, ImageSourcePropType>>;

export const STATE_LAYER_SOURCES: Record<
  PetCharacter,
  Record<PetState, StateLayerMap>
> = {
  shisi: {
    idle: {
      back_hair: require('../../../assets/pets/layers/shisi/idle/back_hair.png'),
      body: require('../../../assets/pets/layers/shisi/idle/body.png'),
      face: require('../../../assets/pets/layers/shisi/idle/face.png'),
      eyes_open: require('../../../assets/pets/layers/shisi/idle/eyes_open.png'),
      mouth: require('../../../assets/pets/layers/shisi/idle/mouth.png'),
      front_hair: require('../../../assets/pets/layers/shisi/idle/front_hair.png'),
      ornament: require('../../../assets/pets/layers/shisi/idle/ornament.png'),
    },
    happy: {
      back_hair: require('../../../assets/pets/layers/shisi/happy/back_hair.png'),
      body: require('../../../assets/pets/layers/shisi/happy/body.png'),
      face: require('../../../assets/pets/layers/shisi/happy/face.png'),
      eyes_open: require('../../../assets/pets/layers/shisi/happy/eyes_open.png'),
      mouth: require('../../../assets/pets/layers/shisi/happy/mouth.png'),
      front_hair: require('../../../assets/pets/layers/shisi/happy/front_hair.png'),
      ornament: require('../../../assets/pets/layers/shisi/happy/ornament.png'),
    },
    sleep: {
      back_hair: require('../../../assets/pets/layers/shisi/sleep/back_hair.png'),
      body: require('../../../assets/pets/layers/shisi/sleep/body.png'),
      face: require('../../../assets/pets/layers/shisi/sleep/face.png'),
      eyes_open: require('../../../assets/pets/layers/shisi/sleep/eyes_open.png'),
      mouth: require('../../../assets/pets/layers/shisi/sleep/mouth.png'),
      front_hair: require('../../../assets/pets/layers/shisi/sleep/front_hair.png'),
      ornament: require('../../../assets/pets/layers/shisi/sleep/ornament.png'),
    },
    read: {
      back_hair: require('../../../assets/pets/layers/shisi/read/back_hair.png'),
      body: require('../../../assets/pets/layers/shisi/read/body.png'),
      face: require('../../../assets/pets/layers/shisi/read/face.png'),
      eyes_open: require('../../../assets/pets/layers/shisi/read/eyes_open.png'),
      mouth: require('../../../assets/pets/layers/shisi/read/mouth.png'),
      front_hair: require('../../../assets/pets/layers/shisi/read/front_hair.png'),
      ornament: require('../../../assets/pets/layers/shisi/read/ornament.png'),
    },
    listen: {
      back_hair: require('../../../assets/pets/layers/shisi/listen/back_hair.png'),
      body: require('../../../assets/pets/layers/shisi/listen/body.png'),
      face: require('../../../assets/pets/layers/shisi/listen/face.png'),
      eyes_open: require('../../../assets/pets/layers/shisi/listen/eyes_open.png'),
      mouth: require('../../../assets/pets/layers/shisi/listen/mouth.png'),
      front_hair: require('../../../assets/pets/layers/shisi/listen/front_hair.png'),
      ornament: require('../../../assets/pets/layers/shisi/listen/ornament.png'),
    },
  },
  alan: {
    idle: {
      back_hair: require('../../../assets/pets/layers/alan/idle/back_hair.png'),
      body: require('../../../assets/pets/layers/alan/idle/body.png'),
      face: require('../../../assets/pets/layers/alan/idle/face.png'),
      eyes_open: require('../../../assets/pets/layers/alan/idle/eyes_open.png'),
      mouth: require('../../../assets/pets/layers/alan/idle/mouth.png'),
      front_hair: require('../../../assets/pets/layers/alan/idle/front_hair.png'),
      ornament: require('../../../assets/pets/layers/alan/idle/ornament.png'),
    },
    happy: {
      back_hair: require('../../../assets/pets/layers/alan/happy/back_hair.png'),
      body: require('../../../assets/pets/layers/alan/happy/body.png'),
      face: require('../../../assets/pets/layers/alan/happy/face.png'),
      eyes_open: require('../../../assets/pets/layers/alan/happy/eyes_open.png'),
      mouth: require('../../../assets/pets/layers/alan/happy/mouth.png'),
      front_hair: require('../../../assets/pets/layers/alan/happy/front_hair.png'),
      ornament: require('../../../assets/pets/layers/alan/happy/ornament.png'),
    },
    sleep: {
      back_hair: require('../../../assets/pets/layers/alan/sleep/back_hair.png'),
      body: require('../../../assets/pets/layers/alan/sleep/body.png'),
      face: require('../../../assets/pets/layers/alan/sleep/face.png'),
      eyes_open: require('../../../assets/pets/layers/alan/sleep/eyes_open.png'),
      mouth: require('../../../assets/pets/layers/alan/sleep/mouth.png'),
      front_hair: require('../../../assets/pets/layers/alan/sleep/front_hair.png'),
      ornament: require('../../../assets/pets/layers/alan/sleep/ornament.png'),
    },
    read: {
      back_hair: require('../../../assets/pets/layers/alan/read/back_hair.png'),
      body: require('../../../assets/pets/layers/alan/read/body.png'),
      face: require('../../../assets/pets/layers/alan/read/face.png'),
      eyes_open: require('../../../assets/pets/layers/alan/read/eyes_open.png'),
      mouth: require('../../../assets/pets/layers/alan/read/mouth.png'),
      front_hair: require('../../../assets/pets/layers/alan/read/front_hair.png'),
      ornament: require('../../../assets/pets/layers/alan/read/ornament.png'),
    },
    listen: {
      back_hair: require('../../../assets/pets/layers/alan/listen/back_hair.png'),
      body: require('../../../assets/pets/layers/alan/listen/body.png'),
      face: require('../../../assets/pets/layers/alan/listen/face.png'),
      eyes_open: require('../../../assets/pets/layers/alan/listen/eyes_open.png'),
      mouth: require('../../../assets/pets/layers/alan/listen/mouth.png'),
      front_hair: require('../../../assets/pets/layers/alan/listen/front_hair.png'),
      ornament: require('../../../assets/pets/layers/alan/listen/ornament.png'),
    },
  },
  xiaoman: {
    idle: {
      back_hair: require('../../../assets/pets/layers/xiaoman/idle/back_hair.png'),
      body: require('../../../assets/pets/layers/xiaoman/idle/body.png'),
      face: require('../../../assets/pets/layers/xiaoman/idle/face.png'),
      eyes_open: require('../../../assets/pets/layers/xiaoman/idle/eyes_open.png'),
      mouth: require('../../../assets/pets/layers/xiaoman/idle/mouth.png'),
      front_hair: require('../../../assets/pets/layers/xiaoman/idle/front_hair.png'),
      ornament: require('../../../assets/pets/layers/xiaoman/idle/ornament.png'),
    },
    happy: {
      back_hair: require('../../../assets/pets/layers/xiaoman/happy/back_hair.png'),
      body: require('../../../assets/pets/layers/xiaoman/happy/body.png'),
      face: require('../../../assets/pets/layers/xiaoman/happy/face.png'),
      eyes_open: require('../../../assets/pets/layers/xiaoman/happy/eyes_open.png'),
      mouth: require('../../../assets/pets/layers/xiaoman/happy/mouth.png'),
      front_hair: require('../../../assets/pets/layers/xiaoman/happy/front_hair.png'),
      ornament: require('../../../assets/pets/layers/xiaoman/happy/ornament.png'),
    },
    sleep: {
      back_hair: require('../../../assets/pets/layers/xiaoman/sleep/back_hair.png'),
      body: require('../../../assets/pets/layers/xiaoman/sleep/body.png'),
      face: require('../../../assets/pets/layers/xiaoman/sleep/face.png'),
      eyes_open: require('../../../assets/pets/layers/xiaoman/sleep/eyes_open.png'),
      mouth: require('../../../assets/pets/layers/xiaoman/sleep/mouth.png'),
      front_hair: require('../../../assets/pets/layers/xiaoman/sleep/front_hair.png'),
      ornament: require('../../../assets/pets/layers/xiaoman/sleep/ornament.png'),
    },
    read: {
      back_hair: require('../../../assets/pets/layers/xiaoman/read/back_hair.png'),
      body: require('../../../assets/pets/layers/xiaoman/read/body.png'),
      face: require('../../../assets/pets/layers/xiaoman/read/face.png'),
      eyes_open: require('../../../assets/pets/layers/xiaoman/read/eyes_open.png'),
      mouth: require('../../../assets/pets/layers/xiaoman/read/mouth.png'),
      front_hair: require('../../../assets/pets/layers/xiaoman/read/front_hair.png'),
      ornament: require('../../../assets/pets/layers/xiaoman/read/ornament.png'),
    },
    listen: {
      back_hair: require('../../../assets/pets/layers/xiaoman/listen/back_hair.png'),
      body: require('../../../assets/pets/layers/xiaoman/listen/body.png'),
      face: require('../../../assets/pets/layers/xiaoman/listen/face.png'),
      eyes_open: require('../../../assets/pets/layers/xiaoman/listen/eyes_open.png'),
      mouth: require('../../../assets/pets/layers/xiaoman/listen/mouth.png'),
      front_hair: require('../../../assets/pets/layers/xiaoman/listen/front_hair.png'),
      ornament: require('../../../assets/pets/layers/xiaoman/listen/ornament.png'),
    },
  },
  generic: {
    idle: {
      back_hair: require('../../../assets/pets/layers/generic/idle/back_hair.png'),
      body: require('../../../assets/pets/layers/generic/idle/body.png'),
      face: require('../../../assets/pets/layers/generic/idle/face.png'),
      eyes_open: require('../../../assets/pets/layers/generic/idle/eyes_open.png'),
      mouth: require('../../../assets/pets/layers/generic/idle/mouth.png'),
      front_hair: require('../../../assets/pets/layers/generic/idle/front_hair.png'),
      ornament: require('../../../assets/pets/layers/generic/idle/ornament.png'),
    },
    happy: {
      back_hair: require('../../../assets/pets/layers/generic/happy/back_hair.png'),
      body: require('../../../assets/pets/layers/generic/happy/body.png'),
      face: require('../../../assets/pets/layers/generic/happy/face.png'),
      eyes_open: require('../../../assets/pets/layers/generic/happy/eyes_open.png'),
      mouth: require('../../../assets/pets/layers/generic/happy/mouth.png'),
      front_hair: require('../../../assets/pets/layers/generic/happy/front_hair.png'),
      ornament: require('../../../assets/pets/layers/generic/happy/ornament.png'),
    },
    sleep: {
      back_hair: require('../../../assets/pets/layers/generic/sleep/back_hair.png'),
      body: require('../../../assets/pets/layers/generic/sleep/body.png'),
      face: require('../../../assets/pets/layers/generic/sleep/face.png'),
      eyes_open: require('../../../assets/pets/layers/generic/sleep/eyes_open.png'),
      mouth: require('../../../assets/pets/layers/generic/sleep/mouth.png'),
      front_hair: require('../../../assets/pets/layers/generic/sleep/front_hair.png'),
      ornament: require('../../../assets/pets/layers/generic/sleep/ornament.png'),
    },
    read: {
      back_hair: require('../../../assets/pets/layers/generic/read/back_hair.png'),
      body: require('../../../assets/pets/layers/generic/read/body.png'),
      face: require('../../../assets/pets/layers/generic/read/face.png'),
      eyes_open: require('../../../assets/pets/layers/generic/read/eyes_open.png'),
      mouth: require('../../../assets/pets/layers/generic/read/mouth.png'),
      front_hair: require('../../../assets/pets/layers/generic/read/front_hair.png'),
      ornament: require('../../../assets/pets/layers/generic/read/ornament.png'),
    },
    listen: {
      back_hair: require('../../../assets/pets/layers/generic/listen/back_hair.png'),
      body: require('../../../assets/pets/layers/generic/listen/body.png'),
      face: require('../../../assets/pets/layers/generic/listen/face.png'),
      eyes_open: require('../../../assets/pets/layers/generic/listen/eyes_open.png'),
      mouth: require('../../../assets/pets/layers/generic/listen/mouth.png'),
      front_hair: require('../../../assets/pets/layers/generic/listen/front_hair.png'),
      ornament: require('../../../assets/pets/layers/generic/listen/ornament.png'),
    },
  },
};

export const RIG_OVERLAY_SOURCES: Record<
  PetCharacter,
  Record<'eyes_closed' | 'mouth_open', ImageSourcePropType>
> = {
  shisi: {
    eyes_closed: require('../../../assets/pets/layers/shisi/eyes_closed.png'),
    mouth_open: require('../../../assets/pets/layers/shisi/mouth_open.png'),
  },
  alan: {
    eyes_closed: require('../../../assets/pets/layers/alan/eyes_closed.png'),
    mouth_open: require('../../../assets/pets/layers/alan/mouth_open.png'),
  },
  xiaoman: {
    eyes_closed: require('../../../assets/pets/layers/xiaoman/eyes_closed.png'),
    mouth_open: require('../../../assets/pets/layers/xiaoman/mouth_open.png'),
  },
  generic: {
    eyes_closed: require('../../../assets/pets/layers/generic/eyes_closed.png'),
    mouth_open: require('../../../assets/pets/layers/generic/mouth_open.png'),
  },
};

/** 共享伪光照（AO / 高光 / 发丝流向），低透明度整帧叠加。 */
export const LIGHTING_SOURCES = {
  ao: require('../../../assets/pets/layers/_lighting/ao.png'),
  highlight: require('../../../assets/pets/layers/_lighting/highlight.png'),
  hairFlow: require('../../../assets/pets/layers/_lighting/hair_flow.png'),
} as const;
