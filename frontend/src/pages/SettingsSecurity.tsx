import { useEffect, useState } from 'react'
import { roleplayConfig, saveRoleplayConfig } from '../api/system'

export default function SettingsSecurity() {
  const [enabled, setEnabled] = useState<boolean | null>(null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    roleplayConfig()
      .then((res) => {
        if (!cancelled) setEnabled(Boolean(res.data?.tavern_mode))
      })
      .catch(() => {
        if (!cancelled) setError('无法读取酒馆模式设置')
      })
    return () => { cancelled = true }
  }, [])

  const toggle = async () => {
    if (enabled === null || saving) return
    const next = !enabled
    setSaving(true)
    setError(null)
    try {
      const res = await saveRoleplayConfig(next)
      if (res.data?.status !== 'ok') {
        setError('保存未生效，设置保持不变')
        return
      }
      setEnabled(Boolean(res.data?.tavern_mode))
    } catch {
      setError('保存失败，设置保持不变')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="space-y-6">
      <section>
        <h3 className="mb-3 text-sm font-semibold text-gray-700">角色扮演尺度</h3>
        <div className="rounded-xl border border-gray-200/60 bg-white/60 p-5 space-y-4">
          <div className="flex items-start justify-between gap-4">
            <div className="space-y-1">
              <p className="text-sm font-medium text-gray-800">酒馆模式</p>
              <p className="text-xs leading-relaxed text-gray-500">
                开启后角色全程第一人称在场、不出戏不说教，角色卡是唯一人设真源；
                允许成年人之间自愿的成人向情感与亲密描写。关闭后只保留基础角色扮演。
              </p>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={enabled === true}
              aria-label="酒馆模式开关"
              disabled={enabled === null || saving}
              onClick={toggle}
              className={`relative mt-1 inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors ${
                enabled ? 'bg-primary-500' : 'bg-gray-300'
              } ${enabled === null ? 'opacity-50' : ''}`}
            >
              <span
                className={`inline-block h-4 w-4 transform rounded-full bg-white shadow transition-transform ${
                  enabled ? 'translate-x-6' : 'translate-x-1'
                }`}
              />
            </button>
          </div>
          {enabled !== null && (
            <p className="text-[11px] text-gray-400">
              当前状态：{enabled ? '已开启（沉浸扮演 + 成人向）' : '已关闭'}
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
