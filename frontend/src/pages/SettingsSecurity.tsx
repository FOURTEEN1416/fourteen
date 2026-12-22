import { useEffect, useState } from 'react'
import { roleplayConfig, saveRoleplayConfig } from '../api/system'

export default function SettingsSecurity() {
  // guardOn = 开启未成年人守护模式；false = 完整真人沉浸（默认）。
  const [guardOn, setGuardOn] = useState<boolean | null>(null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    roleplayConfig()
      .then((res) => {
        if (!cancelled) setGuardOn(Boolean(res.data?.mode === 'guard'))
      })
      .catch(() => {
        if (!cancelled) setError('无法读取未成年人守护设置')
      })
    return () => { cancelled = true }
  }, [])

  const toggle = async () => {
    if (guardOn === null || saving) return
    const next = !guardOn
    setSaving(true)
    setError(null)
    try {
      const res = await saveRoleplayConfig(next)
      if (res.data?.status !== 'ok') {
        setError('保存未生效，设置保持不变')
        return
      }
      setGuardOn(Boolean(res.data?.mode === 'guard'))
    } catch {
      setError('保存失败，设置保持不变')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="space-y-6">
      <section>
        <h3 className="mb-3 text-sm font-semibold text-gray-700">未成年人守护模式</h3>
        <div className="rounded-xl border border-gray-200/60 bg-white/60 p-5 space-y-4">
          <div className="flex items-start justify-between gap-4">
            <div className="space-y-1">
              <p className="text-sm font-medium text-gray-800">未成年人守护模式</p>
              <p className="text-xs leading-relaxed text-gray-500">
                默认关闭：角色全程沉浸扮演、自然接话。开启后进入守护分支，角色第一人称
                在场并守住内容边界，遇到不适话题会温和拉回；适用于未成年人使用场景。
              </p>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={guardOn === true}
              aria-label="未成年人守护模式开关"
              disabled={guardOn === null || saving}
              onClick={toggle}
              className={`relative mt-1 inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors ${
                guardOn ? 'bg-primary-500' : 'bg-gray-300'
              } ${guardOn === null ? 'opacity-50' : ''}`}
            >
              <span
                className={`inline-block h-4 w-4 transform rounded-full bg-white shadow transition-transform ${
                  guardOn ? 'translate-x-6' : 'translate-x-1'
                }`}
              />
            </button>
          </div>
          {guardOn !== null && (
            <p className="text-[11px] text-gray-400">
              当前状态：{guardOn ? '已开启（守护模式）' : '已关闭（完整真人沉浸）'}
            </p>
          )}
          {error && <p className="text-[11px] text-red-500">{error}</p>}
        </div>
      </section>
      <section>
        <h3 className="mb-3 text-sm font-semibold text-gray-700">仍在生效的防护</h3>
        <div className="rounded-xl border border-gray-200/60 bg-white/60 p-5">
          <p className="text-xs leading-relaxed text-gray-500">
            内容审核已移除：输入与输出都不再做关键词拦截或模板替换。
            保留的三项非内容审核能力是 AI 自述净化（防止自称 AI/语言模型）、PII 匿名化、提示注入检测。
          </p>
        </div>
      </section>
    </div>
  )
}
