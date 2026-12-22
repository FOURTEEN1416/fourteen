package com.fourteen.aigirlfriend.dsh

/**
 * 设备操控通道（screen / tap / type / back / openApp）。
 *
 * 骨架：未接无障碍 / Shizuku / root 执行器前，所有动作返回结构化失败，不抛未捕获异常。
 * 上游参考实现：
 * - `third_party/dsh-go/app/android/.../phone/`（a11y、background、runtime、shell、skills、root）
 * - `third_party/operit/app/src/main/java/.../defaultTool/accessbility|root|system`
 * - `third_party/operit/showerclient/`（投屏 / Shell 环境桥）
 */
data class DeviceActionResult(
    val ok: Boolean,
    val error: String? = null,
    val detail: Map<String, Any?> = emptyMap()
)

class DshDeviceControl(private val engine: DshEngine) {

    fun screen(): DeviceActionResult = notReady()

    fun tap(x: Float, y: Float): DeviceActionResult = notReady()

    fun type(text: String): DeviceActionResult = notReady()

    fun back(): DeviceActionResult = notReady()

    fun openApp(packageName: String): DeviceActionResult = notReady()

    private fun notReady(): DeviceActionResult = DeviceActionResult(
        ok = false,
        error = "device control unavailable: engine not ready or a11y/root channel missing"
    )
}
