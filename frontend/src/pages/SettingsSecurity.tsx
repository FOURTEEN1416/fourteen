export default function SettingsSecurity() {
  return (
    <div className="space-y-6">
      <section>
        <h3 className="mb-3 text-sm font-semibold text-gray-700">内容安全</h3>
        <div className="rounded-xl border border-gray-200/60 bg-white/60 p-5 space-y-2">
          <p className="text-sm text-gray-700">
            内容安全模块已移除（2026-12-11 用户裁决）：输入与输出均不再做关键词拦截与模板替换。
          </p>
          <p className="text-xs text-gray-500">
            仍在生效的防护只有两项：防止模型自称 AI 的出戏净化、PII 匿名化与提示注入检测。角色人设、语气与边界请在「角色设置」里调。
          </p>
        </div>
      </section>
    </div>
  )
}
