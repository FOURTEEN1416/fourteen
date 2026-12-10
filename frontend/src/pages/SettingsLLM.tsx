import { useState, useEffect } from 'react'
import { useLocation } from 'react-router-dom'
import { Toggle } from '../components/shared'
import { config as fetchConfig, saveConfig, userLlmConfig, saveUserLlmConfig, testUserLlmConfig, getCacheStats, invalidateCache } from '../api/system'
import { listProviders, type ProviderOption } from '../api/llmProviders'
import ProviderGuideModal from '../components/llm/ProviderGuideModal'
import { useAuthStore } from '../store/authStore'
import { BookOpen, Loader2, PlugZap } from 'lucide-react'

/** POST /api/config 的 save_receipt 契约（observability/config_manager.py） */
interface SaveReceipt {
  persisted_version?: number
  effective_version?: number
  in_sync?: boolean
  applied_live?: string[]
  restart_required?: string[]
  unsupported?: string[]
}

/** 把回执翻译成「还需要用户知道的事」；全部生效则返回 null（不制造噪音） */
function describeReceipt(receipt: SaveReceipt | undefined): string | null {
  if (!receipt) return null
  const parts: string[] = []
  if (receipt.restart_required?.length) {
    parts.push(`需重启服务后生效：${receipt.restart_required.join('、')}`)
  }
  if (receipt.unsupported?.length) {
    parts.push(`当前不支持、开启也无效果：${receipt.unsupported.join('、')}`)
  }
  if (receipt.in_sync === false) {
    parts.push('本进程尚未应用该配置（保存已落盘，其他 worker 以磁盘版本为准）')
  }
  return parts.length ? parts.join('；') : null
}

function SettingsLLM() {
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [success, setSuccess] = useState(false)
  /** W11-D5：保存回执里的「未完全生效」事实（restart_required / unsupported / in_sync=false） */
  const [saveNotice, setSaveNotice] = useState<string | null>(null)
  const [configSource, setConfigSource] = useState<'user' | 'global'>('global')

  // 供应商清单（从后端拉取，不再硬编码）
  const [providerOptions, setProviderOptions] = useState<ProviderOption[]>([])
  const [providersLoading, setProvidersLoading] = useState(true)
  const [guideModalProvider, setGuideModalProvider] = useState<ProviderOption | null>(null)

  // 获取当前用户角色（从 zustand authStore）
  const user = useAuthStore(s => s.user)
  const isAdmin = user?.role === 'admin'

  // 核心连接参数
  const [provider, setProvider] = useState('auto')
  const [modelName, setModelName] = useState('')
  const [apiKey, setApiKey] = useState('')
  const [apiBase, setApiBase] = useState('')
  // NEW-13④：已保存密钥状态可见（'****' 回显被转空串后，「从未配置」与「已配置」界面完全一样）
  const [hasSavedKey, setHasSavedKey] = useState(false)
  // NEW-13①：连通性测试状态
  const [testing, setTesting] = useState(false)
  const [testResult, setTestResult] = useState<{ ok: boolean; latency_ms?: number; preview?: string; error?: string } | null>(null)
  // NEW-13②：403 自动跳转带来的 ?byok=1 → 就地提示（旧实现全前端无人读取该参数）
  const location = useLocation()
  const byokRedirect = new URLSearchParams(location.search).get('byok') === '1'

  // 生成参数
  const [temperature, setTemperature] = useState(0.85)
  const [maxTokens, setMaxTokens] = useState(2048)

  // 缓存
  const [llmCache, setLlmCache] = useState(true)
  const [cacheDuration, setCacheDuration] = useState(30)
  const [cacheStatus, setCacheStatus] = useState<{
    integrated?: boolean
    available?: boolean
    status?: string
    backend?: string
    stats?: { hits?: number; misses?: number; hit_rate?: number; cached_keys?: number; saved_tokens?: number }
  } | null>(null)
  const [cacheBusy, setCacheBusy] = useState(false)

  const refreshCacheStats = () => {
    getCacheStats()
      .then(res => setCacheStatus((res.data ?? null) as typeof cacheStatus))
      .catch(() => setCacheStatus(null))
  }

  useEffect(() => {
    refreshCacheStats()
  }, [])

  // ── 拉取供应商清单（不依赖 isAdmin，公开接口） ──
  /* eslint-disable react-hooks/set-state-in-effect -- data fetching on mount, cancelled flag 防竞态 */
  useEffect(() => {
    let cancelled = false
    setProvidersLoading(true)
    listProviders()
      .then(res => {
        if (cancelled) return
        setProviderOptions(res.providers ?? [])
      })
      .catch((err: unknown) => {
        if (cancelled) return
        // 拉取失败时降级为最小可用清单，避免页面卡死
        console.warn('Failed to load providers list:', err)
        setProviderOptions([
          {
            key: 'auto', name: '自动回退（推荐）', description: '按优先级依次尝试可用供应商',
            sort_order: 0, is_special: true, is_preset: true,
            guide: { apply_url: '', free_quota: '', steps: [], tips: [], warnings: [] },
          },
        ])
      })
      .finally(() => {
        if (!cancelled) setProvidersLoading(false)
      })
    return () => { cancelled = true }
  }, [])

  // 加载配置：普通用户用 /user/llm-config，admin 用全局 /config（默认）或用户级
  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError(null)

    const useUserApi = !isAdmin
    const fetchFn = useUserApi ? userLlmConfig : fetchConfig

    fetchFn()
      .then(res => {
        if (cancelled) return
        const data = res.data ?? {}
        const llm = useUserApi ? (data.llm ?? {}) : (data.llm ?? {})
        const source = useUserApi ? (data.source ?? 'global') : 'global'
        setConfigSource(source)
        setProvider(llm.provider ?? 'auto')
        setModelName(llm.model || llm.primary_model || '')
        setHasSavedKey(llm.api_key === '****')
        setApiKey(llm.api_key && llm.api_key !== '****' ? llm.api_key : '')
        setApiBase(llm.api_base ?? '')
        setTemperature(Number(llm.temperature) || 0.85)
        setMaxTokens(llm.max_tokens ?? 2048)
        const cache = llm.cache ?? {}
        setLlmCache(cache.enabled !== false)
        setCacheDuration(Math.max(1, Math.round((cache.ttl ?? 604800) / 60)))
      })
      .catch((err: unknown) => {
        if (cancelled) return
        setError(err instanceof Error ? err.message : '加载配置失败')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })

    return () => { cancelled = true }
  }, [isAdmin])
  /* eslint-enable react-hooks/set-state-in-effect */

  const handleSave = async () => {
    setSaving(true)
    setError(null)
    setSuccess(false)
    setSaveNotice(null)

    // NEW-13⑤：已禁用供应商保存也不生效，当场拦下（不再静默成功）
    if (provider !== 'auto' && selectedProvider?.enabled === false) {
      setError('所选供应商已被禁用，保存后也不会生效——请选择其他供应商')
      setSaving(false)
      return
    }

    try {
      const llmConfig: Record<string, unknown> = {
        provider,
        model: modelName,
        primary_model: modelName,
        api_base: apiBase,
        temperature,
        max_tokens: maxTokens,
        cache: {
          enabled: llmCache,
          ttl: cacheDuration * 60,
        },
      }
      // GET 返回 ****。空输入表示保留原 key；只有新输入的值才发送。
      if (apiKey && apiKey !== '****') llmConfig.api_key = apiKey

      const saveFn = isAdmin ? saveConfig : saveUserLlmConfig
      const res = await saveFn({ llm: llmConfig })
      // W11-D5：保存成功 ≠ 全部生效。后端 save_receipt 明示哪些字段要重启、
      // 哪些不支持、本进程是否已同步；旧实现只看 HTTP 200 就给绿色「已保存」。
      const receipt = (res?.data as { save_receipt?: SaveReceipt } | undefined)?.save_receipt
      setSaveNotice(describeReceipt(receipt))
      setSuccess(true)
      refreshCacheStats()
      setTimeout(() => setSuccess(false), 3000)
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : '保存配置失败')
    } finally {
      setSaving(false)
    }
  }

  // 当前选中的供应商对象（用于显示教程按钮）
  const selectedProvider = providerOptions.find(p => p.key === provider)
  // 是否需要显示连接参数（auto 不需要，custom 和真实供应商需要）
  const showConnectionParams = provider !== 'auto'

  // NEW-13①：连通性测试——与保存同形状发后端，走真实构造路径（SSRF/缺 Key 拦截原样生效）
  const handleTest = async () => {
    setTesting(true)
    setTestResult(null)
    try {
      const llmConfig: Record<string, unknown> = {
        provider,
        model: modelName,
        api_base: apiBase,
      }
      if (apiKey && apiKey !== '****') llmConfig.api_key = apiKey
      const res = await testUserLlmConfig({ llm: llmConfig })
      setTestResult(res)
    } catch (err: unknown) {
      setTestResult({ ok: false, error: err instanceof Error ? err.message : '测试请求失败' })
    } finally {
      setTesting(false)
    }
  }

  if (loading) {
    return (
      <div className="space-y-6" role="status" aria-label="加载配置中">
        {['模型供应商', '生成参数', 'LLM 缓存'].map(title => (
          <section key={title}>
            <h3 className="mb-3 text-sm font-semibold text-gray-400">{title}</h3>
            <div className="glass-card rounded-xl p-4 space-y-4">
              <div className="h-4 w-1/3 rounded animate-pulse bg-white/50" />
              <div className="h-9 w-full rounded-lg animate-pulse bg-white/40" />
              <div className="h-4 w-1/2 rounded animate-pulse bg-white/40" />
            </div>
          </section>
        ))}
      </div>
    )
  }

  return (
    <div className="space-y-6">
      {/* NEW-13②：聊天失败 403 自动跳转 ?byok=1 —— 旧实现全前端无人读取该参数 */}
      {byokRedirect && (
        <div className="bg-amber-50 border border-amber-200 text-amber-800 rounded-lg px-4 py-3 text-sm" data-testid="byok-redirect-hint">
          对话失败是因为还没有配置你自己的模型凭证。请在下方选择供应商并保存 <strong>API Key</strong>，保存成功后回到微信继续对话即可。
        </div>
      )}
      {/* 配置来源指示 */}
      <div className="text-xs text-gray-400">
        {isAdmin
          ? '当前编辑：全局默认配置（所有用户回退使用）'
          : configSource === 'user'
            ? '当前编辑：你的个人 LLM 配置（独立于其他用户）'
            : '当前使用全局默认配置，保存后将创建你的个人配置'
        }
      </div>
      {error && (
        <div className="bg-red-50 border border-red-200 text-red-700 rounded-lg px-4 py-3 text-sm">
          {error}
          <button onClick={() => setError(null)} className="float-right font-semibold">&times;</button>
        </div>
      )}
      {success && (
        <div className="bg-green-50 border border-green-200 text-green-700 rounded-lg px-4 py-3 text-sm">
          设置已保存
        </div>
      )}
      {saveNotice && (
        <div className="bg-amber-50 border border-amber-200 text-amber-800 rounded-lg px-4 py-3 text-sm">
          {saveNotice}
          <button onClick={() => setSaveNotice(null)} className="float-right font-semibold">&times;</button>
        </div>
      )}

      {/* 2026-09-19 审美批次：宽屏双列栅格，消除左贴窄列 + 右半全空 */}
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-6 items-start">
      {/* 供应商选择 */}
      <section>
        <div className="flex items-center justify-between mb-3">
          <h3 className="text-sm font-semibold text-gray-700">LLM 供应商</h3>
          {selectedProvider && selectedProvider.guide && (
            <button
              onClick={() => setGuideModalProvider(selectedProvider)}
              className="inline-flex items-center gap-1 px-2.5 py-1 text-xs font-medium text-primary-600 bg-primary-50 hover:bg-primary-100 rounded-lg transition-colors"
            >
              <BookOpen className="w-3.5 h-3.5" />
              查看申请教程
            </button>
          )}
        </div>
        <div className="glass-card rounded-xl p-4 space-y-2">
          {providersLoading ? (
            <div className="flex items-center justify-center py-6">
              <Loader2 className="w-4 h-4 animate-spin text-primary-400" />
              <span className="ml-2 text-xs text-gray-400">加载供应商清单...</span>
            </div>
          ) : providerOptions.length === 0 ? (
            <div className="text-center py-6 text-xs text-gray-400">暂无可用供应商</div>
          ) : (
            providerOptions.map((opt) => (
              <label
                key={opt.key}
                className={`flex items-center gap-3 rounded-lg px-3 py-2.5 cursor-pointer transition
                  ${provider === opt.key ? 'bg-primary-50 ring-1 ring-primary-200' : 'hover:bg-gray-50'}`}
              >
                <input
                  type="radio"
                  name="provider"
                  value={opt.key}
                  checked={provider === opt.key}
                  onChange={(e) => setProvider(e.target.value)}
                  className="accent-primary-500"
                />
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2">
                    <p className="text-sm font-medium text-gray-700">{opt.name}</p>
                    {opt.is_special && (
                      <span className="text-[9px] px-1.5 py-0.5 bg-gray-100 text-gray-500 rounded">特殊</span>
                    )}
                    {!opt.is_special && opt.enabled === false && (
                      <span className="text-[9px] px-1.5 py-0.5 bg-gray-100 text-gray-400 rounded">已禁用</span>
                    )}
                  </div>
                  <p className="text-xs text-gray-400 truncate">{opt.description}</p>
                </div>
                <button
                  type="button"
                  onClick={(e) => { e.preventDefault(); setGuideModalProvider(opt) }}
                  className="shrink-0 p-2.5 text-gray-400 hover:text-primary-500 transition-colors"
                  title="查看教程"
                >
                  <BookOpen className="w-3.5 h-3.5" />
                </button>
              </label>
            ))
          )}
        </div>
      </section>

      {/* 连接参数 */}
      {showConnectionParams && (
        <section>
          <h3 className="text-sm font-semibold text-gray-700 mb-3">连接参数</h3>
          <div className="glass-card rounded-xl p-4 space-y-4">
            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 sm:gap-4">
              <div>
                <p className="text-sm text-gray-700">API 地址</p>
                <p className="text-xs text-gray-400">格式: https://xxx.com/v1</p>
              </div>
              <input
                type="text"
                value={apiBase}
                onChange={(e) => setApiBase(e.target.value)}
                placeholder={selectedProvider?.api_base || 'https://api.example.com/v1'}
                className="w-full sm:w-56 px-3 py-1.5 text-xs input-macaron rounded-lg outline-none focus:ring-2 focus:ring-primary-400/50"
              />
            </div>
            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 sm:gap-4">
              <div>
                <p className="text-sm text-gray-700">
                  API Key
                  {hasSavedKey && !apiKey && (
                    <span className="ml-2 rounded-full bg-green-100 px-1.5 py-0.5 text-[9px] text-green-600 align-middle" data-testid="key-saved-badge">
                      已保存密钥
                    </span>
                  )}
                </p>
                <p className="text-xs text-gray-400">从供应商后台获取</p>
              </div>
              <input
                type="password"
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                placeholder={hasSavedKey ? '已保存（输入新值可更换）' : 'sk-...'}
                className="w-full sm:w-56 px-3 py-1.5 text-xs input-macaron rounded-lg outline-none focus:ring-2 focus:ring-primary-400/50"
              />
            </div>
            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 sm:gap-4">
              <div>
                <p className="text-sm text-gray-700">模型名称</p>
                <p className="text-xs text-gray-400">如 glm-5.2, deepseek-chat</p>
              </div>
              <input
                type="text"
                value={modelName}
                onChange={(e) => setModelName(e.target.value)}
                placeholder={selectedProvider?.model || 'model-name'}
                className="w-full sm:w-56 px-3 py-1.5 text-xs input-macaron rounded-lg outline-none focus:ring-2 focus:ring-primary-400/50"
              />
            </div>
            {/* NEW-13①：保存前先测连通性——错 Key 当场报错，不再延迟到聊天才爆 */}
            <div className="pt-1 border-t border-gray-100 space-y-2">
              <button
                type="button"
                onClick={() => void handleTest()}
                disabled={testing || provider === 'auto'}
                title={provider === 'auto' ? '「自动回退」不支持一键测试，请选择具体供应商' : '用当前参数向供应商发一次真实请求'}
                className="inline-flex items-center gap-1.5 rounded-lg border border-primary-200 bg-primary-50 px-3 py-1.5 text-xs font-medium text-primary-600 hover:bg-primary-100 transition-colors disabled:opacity-40"
              >
                {testing ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <PlugZap className="w-3.5 h-3.5" />}
                {testing ? '测试中…' : '测试连接'}
              </button>
              {testResult && (
                <p
                  data-testid="llm-test-result"
                  className={`text-xs rounded-lg px-3 py-2 ${
                    testResult.ok
                      ? 'bg-green-50 text-green-700'
                      : 'bg-red-50 text-red-600'
                  }`}
                >
                  {testResult.ok
                    ? `连接成功（${testResult.latency_ms ?? '?'}ms）${testResult.preview ? `：${testResult.preview}` : ''}`
                    : `连接失败：${testResult.error || '未知错误'}`}
                </p>
              )}
            </div>
          </div>
          {selectedProvider?.guide?.apply_url && (
            <p className="mt-2 text-xs text-gray-400">
              申请地址: <a href={selectedProvider.guide.apply_url} target="_blank" rel="noopener noreferrer" className="text-primary-500 hover:underline">{selectedProvider.guide.apply_url}</a>
              &nbsp;— {selectedProvider.guide.free_quota}
            </p>
          )}
        </section>
      )}

      {/* 生成参数 */}
      <section>
        <h3 className="text-sm font-semibold text-gray-700 mb-3">生成参数</h3>
        <div className="glass-card rounded-xl p-4 space-y-5">
          {/* 温度 */}
          <div>
            <div className="flex items-center justify-between mb-2">
              <div>
                <p className="text-sm text-gray-700">温度</p>
                <p className="text-xs text-gray-400">生成随机性（0-1）</p>
              </div>
              <span className="text-sm font-semibold text-gray-700 tabular-nums w-10 text-right">
                {Number(temperature || 0).toFixed(2)}
              </span>
            </div>
            <input
              type="range"
              min={0}
              max={1}
              step={0.01}
              value={temperature}
              onChange={(e) => setTemperature(parseFloat(e.target.value))}
              className="w-full accent-primary-500"
            />
            <div className="flex justify-between text-[10px] text-gray-400">
              <span>0（确定）</span>
              <span>0.5（平衡）</span>
              <span>1（随机）</span>
            </div>
          </div>

          {/* 最大 Token */}
          <div className="flex items-center justify-between pt-2 border-t border-gray-100">
            <div>
              <p className="text-sm text-gray-700">最大 Token</p>
              <p className="text-xs text-gray-400">单次生成的最大 Token 数</p>
            </div>
            <input
              type="number"
              value={maxTokens}
              onChange={(e) => setMaxTokens(parseInt(e.target.value) || 2048)}
              min={256}
              max={32768}
              step={256}
              className="w-24 px-3 py-1.5 text-xs input-macaron rounded-lg outline-none focus:ring-2 focus:ring-primary-400/50 text-center"
            />
          </div>
        </div>
      </section>

      {/* LLM 缓存 */}
      <section>
        <h3 className="text-sm font-semibold text-gray-700 mb-3">LLM 缓存</h3>
        <div className="glass-card rounded-xl p-4 space-y-4">
          {cacheStatus?.integrated ? (
            <div className="rounded-lg bg-emerald-50 border border-emerald-200 px-3 py-2 space-y-1" data-testid="cache-integrated">
              <p className="text-xs text-emerald-700">
                已接线：摘要 / 事实抽取 / 反思等低温度辅助调用会命中缓存，角色主回复不缓存（避免复读）。
              </p>
              <p className="text-xs text-emerald-600" data-testid="cache-stats-line">
                后端 {cacheStatus.backend === 'redis' ? 'Redis' : '进程内 LRU'} · 命中 {cacheStatus.stats?.hits ?? 0} 次 /
                未命中 {cacheStatus.stats?.misses ?? 0} 次 · 命中率{' '}
                {Math.round((cacheStatus.stats?.hit_rate ?? 0) * 100)}% · 当前键 {cacheStatus.stats?.cached_keys ?? 0} 个
                {cacheStatus.status === 'disabled' ? ' · 缓存当前已关闭' : ''}
              </p>
            </div>
          ) : (
            <div className="rounded-lg bg-amber-50 border border-amber-200 px-3 py-2">
              <p className="text-xs text-amber-700" data-testid="cache-not-integrated">
                正在读取缓存状态；若持续显示此提示，说明后端未返回 integrated=true。
              </p>
            </div>
          )}
          <fieldset
            disabled={!isAdmin || cacheBusy}
            className={!isAdmin ? 'space-y-4 opacity-60' : 'space-y-4'}
            aria-disabled={!isAdmin || cacheBusy}
            data-testid="cache-controls"
          >
            <div className="flex items-center justify-between">
              <div>
                <p className="text-sm text-gray-700">启用缓存</p>
                <p className="text-xs text-gray-400">
                  {isAdmin ? '缓存低温度辅助调用，减少重复请求与 token 消耗' : '缓存为全局设置，仅管理员可修改'}
                </p>
              </div>
              <Toggle
                checked={llmCache}
                onChange={(v: boolean) => setLlmCache(v)}
              />
            </div>
            <div className="flex items-center justify-between">
              <div>
                <p className="text-sm text-gray-700">缓存时长</p>
                <p className="text-xs text-gray-400">缓存保留时间（分钟）</p>
              </div>
              <input
                type="number"
                value={cacheDuration}
                onChange={(e) => setCacheDuration(parseInt(e.target.value) || 0)}
                min={1}
                max={525600}
                className="w-24 px-3 py-1.5 text-xs input-macaron rounded-lg outline-none focus:ring-2 focus:ring-primary-400/50 text-center"
              />
            </div>
          </fieldset>
          {isAdmin && cacheStatus?.integrated && (
            <div className="flex justify-end">
              <button
                type="button"
                disabled={cacheBusy}
                data-testid="cache-invalidate"
                onClick={async () => {
                  setCacheBusy(true)
                  try {
                    await invalidateCache('*')
                    refreshCacheStats()
                  } catch {
                    setError('清空缓存失败')
                  } finally {
                    setCacheBusy(false)
                  }
                }}
                className="px-3 py-1.5 text-xs rounded-lg border border-gray-200 text-gray-600 hover:bg-gray-50 disabled:opacity-50"
              >
                {cacheBusy ? '处理中…' : '清空缓存'}
              </button>
            </div>
          )}
        </div>
      </section>
      </div>

      <div className="flex justify-end pt-4">
        <button
          onClick={handleSave}
          disabled={saving}
          className="px-6 py-2 text-sm font-medium text-white rounded-lg bg-primary-500 hover:bg-primary-600 disabled:bg-gray-300 transition-all shadow-sm"
        >
          {saving ? '保存中...' : '保存设置'}
        </button>
      </div>

      {/* 教程弹窗 */}
      <ProviderGuideModal
        provider={guideModalProvider}
        open={!!guideModalProvider}
        onClose={() => setGuideModalProvider(null)}
      />
    </div>
  )
}

export default SettingsLLM
