/**
 * 原生 OpenGL 立绘舞台桥（Android `AgfStage` ViewManager）。
 *
 * 组件在模块作用域只创建一次，避免父组件重渲染时重建 GLSurfaceView。
 * 非 Android 平台（Web / Jest）渲染空占位 View。
 */

import React from 'react';
import { Platform, View, requireNativeComponent, type StyleProp, type ViewStyle } from 'react-native';

interface NativeStageProps {
  character: string;
  bgColor?: string;
  reduceMotion?: boolean;
  style?: StyleProp<ViewStyle>;
}

const NativeStage =
  Platform.OS === 'android' ? requireNativeComponent<NativeStageProps>('AgfStage') : null;

export function LiveStageNative(props: NativeStageProps) {
  if (!NativeStage) return <View style={props.style} pointerEvents="none" />;
  return <NativeStage {...props} />;
}

export default LiveStageNative;
