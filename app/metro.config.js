// Metro 配置：expo-sqlite 的 Web 端依赖 wa-sqlite.wasm，
// 必须把 wasm 当作静态资源打包，否则 `expo export --platform web` 会解析失败。
const { getDefaultConfig } = require('expo/metro-config');

const config = getDefaultConfig(__dirname);

if (!config.resolver.assetExts.includes('wasm')) {
  config.resolver.assetExts.push('wasm');
}

module.exports = config;