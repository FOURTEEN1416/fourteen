/**
 * TanStack Query 客户端（冻结）。App 读多写少，缓存以 thread/character 为键。
 */

import { QueryClient } from '@tanstack/react-query';

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30_000,
      gcTime: 5 * 60_000,
      retry: 1,
    },
    mutations: {
      retry: 0,
    },
  },
});

export const qk = {
  bootstrap: ['bootstrap'] as const,
  now: (cid: string) => ['world', 'now', cid] as const,
  life: (cid: string) => ['world', 'life', cid] as const,
  relations: (cid: string) => ['world', 'relations', cid] as const,
  replay: (cid: string) => ['world', 'replay', cid] as const,
  daily: (cid: string, day: string) => ['world', 'daily', cid, day] as const,
  thread: (cid: string) => ['chat', 'thread', cid] as const,
  transcript: (roomId: string) => ['group', 'transcript', roomId] as const,
};
