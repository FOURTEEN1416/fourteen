package com.fourteen.aigirlfriend.dsh

import android.content.Context
import java.util.concurrent.atomic.AtomicReference

/**
 * DSH 引擎宿主状态机。
 *
 * 对接上游 dsh-go 执行层（PRoot/termux 根文件系统 + 本地 `aiy/` HTTP 服务）：本类只负责
 * 拉起 / 停止 / 状态上报；rootfs 与桥接服务由 runtime 构建产物提供，见
 * `scripts/dsh-runtime-build.sh` 与 `third_party/dsh-go/runtime`。
 *
 * 诚实约束：当前骨架未随 APK 分发 rootfs，`start()` 在缺少 runtime 资产时进入 FAILED 并给出
 * 明确 reason，不假装 ready。READY 只能由真实健康检查回调置位。
 */
enum class DshEngineState { STOPPED, BOOTING, READY, FAILED }

data class DshEngineStatus(
    val state: String,
    val endpoint: String?,
    val runtimeInstalled: Boolean,
    val reason: String?,
    val version: String?
)

class DshEngine(private val context: Context) {
    private val stateRef = AtomicReference(DshEngineState.STOPPED)

    @Volatile private var endpoint: String? = null
    @Volatile private var reason: String? = null

    fun status(): DshEngineStatus = DshEngineStatus(
        state = stateRef.get().name.lowercase(),
        endpoint = endpoint,
        runtimeInstalled = runtimeInstalled(),
        reason = reason,
        version = VERSION
    )

    /** 拉起引擎。rootfs 缺失 → FAILED；rootfs 在位但桥接未就绪 → BOOTING。 */
    fun start(): DshEngineStatus {
        if (!runtimeInstalled()) {
            stateRef.set(DshEngineState.FAILED)
            reason = "runtime rootfs 未安装（installRuntime 未完成或资产缺失）"
            return status()
        }
        stateRef.set(DshEngineState.BOOTING)
        reason = null
        // 骨架：rootfs 桥接拉起与健康检查待 runtime 资产接入后补全；READY 由健康检查回调置位。
        return status()
    }

    fun stop(): DshEngineStatus {
        stateRef.set(DshEngineState.STOPPED)
        endpoint = null
        reason = "stopped by host"
        return status()
    }

    /** 安装/校验 runtime 资产。骨架返回当前资产是否在位，解压流程待接入。 */
    fun installRuntime(): Boolean = runtimeInstalled()

    fun runtimeInstalled(): Boolean {
        val dir = context.filesDir.resolve("dsh-runtime")
        return dir.exists() && dir.listFiles()?.isNotEmpty() == true
    }

    companion object {
        const val VERSION = "0.1.0"
        const val DEFAULT_PORT = 3080
    }
}
