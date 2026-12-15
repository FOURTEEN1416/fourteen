/**
 * 主题上下文（冻结）：把 tokens 与当前主题交给所有 feature。
 */

import React, { createContext, useContext, useMemo } from 'react';

import { Theme, ThemeName, themes, typeScale, TypeScale } from './tokens';

interface ThemeCtx {
  theme: Theme;
  name: ThemeName;
  type: TypeScale;
  fontScale: number;
}

const Ctx = createContext<ThemeCtx>({
  theme: themes.daylight,
  name: 'daylight',
  type: typeScale(1),
  fontScale: 1,
});

export function ThemeProvider({
  name,
  fontScale,
  children,
}: {
  name: ThemeName;
  fontScale: number;
  children: React.ReactNode;
}) {
  const value = useMemo<ThemeCtx>(
    () => ({ theme: themes[name] ?? themes.daylight, name, type: typeScale(fontScale), fontScale }),
    [name, fontScale],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useTheme(): ThemeCtx {
  return useContext(Ctx);
}
