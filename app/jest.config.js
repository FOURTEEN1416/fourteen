/**
 * Jest 配置（Expo 58 / RN 0.88 / Jest 30）。
 * preset: jest-expo 已内置 RN 平台 mock、TS/JS 转译与 metro 资产映射；
 * 这里只收敛测试目录与忽略产物目录。
 *
 * 测试目录约定：app/__tests__/**\/*.test.ts(x)
 * （也允许在源码旁共置 __tests__ 目录，testMatch 同样命中。）
 *
 * transformIgnorePatterns 沿用 jest-expo 官方模板：
 * 放行 react-native / @react-native / expo / @expo / react-navigation 等需要转译的包，
 * 其余 node_modules 不转译。
 */

/** @type {import('jest').Config} */
module.exports = {
  preset: 'jest-expo',
  testMatch: ['**/__tests__/**/*.test.ts', '**/__tests__/**/*.test.tsx'],
  testPathIgnorePatterns: [
    '/node_modules/',
    '/dist/',
    '/dist-check/',
    '/dist-cloud/',
    '/dist-web/',
    '/android/',
  ],
  moduleFileExtensions: ['ts', 'tsx', 'js', 'jsx', 'json'],
  clearMocks: true,
};
