package com.fourteen.aigirlfriend.dsh

import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.bridge.ReadableMap
import com.facebook.react.bridge.WritableMap

/**
 * RN 原生模块 `DshEngine`：DSH 引擎宿主桥。
 *
 * 接口对齐施工指南 §5.2 / §5.3：
 * - 生命周期：start / stop / status / installRuntime
 * - 任务桥：submit(task) → {taskId}；approve(sessionId, approvalId, decision)；cancel(sessionId)
 * - 事件：SSE 事件经 `dsh-engine-events` 事件通道下发（delta / tool / approval / done / error），
 *   JS 侧用 NativeDeviceEventEmitter 订阅，事件体含 `taskId` / `type` / `payload`。
 * - 设备：screen / tap / type / back / openApp
 *
 * 骨架诚实约束：引擎未 READY 或桥接未接线时，Promise 以结构化错误 reject，不伪造成功结果。
 */
class DshEngineModule(
    private val reactContext: ReactApplicationContext
) : ReactContextBaseJavaModule(reactContext) {

    private val engine = DshEngine(reactContext)
    private val device = DshDeviceControl(engine)

    override fun getName(): String = "DshEngine"

    // ---- 生命周期 ----

    @ReactMethod
    fun start(promise: Promise) = promise.resolve(engine.start().toWritableMap())

    @ReactMethod
    fun stop(promise: Promise) = promise.resolve(engine.stop().toWritableMap())

    @ReactMethod
    fun status(promise: Promise) = promise.resolve(engine.status().toWritableMap())

    @ReactMethod
    fun installRuntime(promise: Promise) {
        val installed = engine.installRuntime()
        promise.resolve(Arguments.createMap().apply { putBoolean("ok", installed) })
    }

    // ---- 任务桥 ----

    /** 提交任务：`options` 含 sessionId / text / attachments? / profile?。 */
    @ReactMethod
    fun submit(options: ReadableMap, promise: Promise) {
        val status = engine.status()
        if (status.state != "ready") {
            promise.reject("ENGINE_NOT_READY", status.reason ?: "engine not ready")
            return
        }
        // 骨架：HTTP 提交到 {endpoint}/aiy/task；runtime 桥接就绪后实现。
        promise.reject("NOT_IMPLEMENTED", "submit: runtime bridge not wired")
    }

    @ReactMethod
    fun approve(sessionId: String?, approvalId: String?, decision: String?, promise: Promise) {
        rejectUnlessReady(promise)
    }

    @ReactMethod
    fun cancel(sessionId: String?, promise: Promise) {
        rejectUnlessReady(promise)
    }

    private fun rejectUnlessReady(promise: Promise) {
        val status = engine.status()
        if (status.state != "ready") {
            promise.reject("ENGINE_NOT_READY", status.reason ?: "engine not ready")
        } else {
            promise.reject("NOT_IMPLEMENTED", "runtime bridge not wired")
        }
    }

    // ---- 设备 ----

    @ReactMethod
    fun screen(promise: Promise) = promise.resolve(device.screen().toWritableMap())

    @ReactMethod
    fun tap(x: Double, y: Double, promise: Promise) {
        promise.resolve(device.tap(x.toFloat(), y.toFloat()).toWritableMap())
    }

    @ReactMethod
    fun type(text: String, promise: Promise) {
        promise.resolve(device.type(text).toWritableMap())
    }

    @ReactMethod
    fun back(promise: Promise) = promise.resolve(device.back().toWritableMap())

    @ReactMethod
    fun openApp(packageName: String, promise: Promise) {
        promise.resolve(device.openApp(packageName).toWritableMap())
    }

    // ---- 映射 ----

    private fun DshEngineStatus.toWritableMap(): WritableMap = Arguments.createMap().apply {
        putString("state", state)
        putString("endpoint", endpoint)
        putBoolean("runtimeInstalled", runtimeInstalled)
        putString("reason", reason)
        putString("version", version)
    }

    private fun DeviceActionResult.toWritableMap(): WritableMap = Arguments.createMap().apply {
        putBoolean("ok", ok)
        putString("error", error)
        val detailMap = Arguments.createMap()
        detail.forEach { (k, v) ->
            when (v) {
                null -> detailMap.putNull(k)
                is Boolean -> detailMap.putBoolean(k, v)
                is Double -> detailMap.putDouble(k, v)
                is Int -> detailMap.putInt(k, v)
                is String -> detailMap.putString(k, v)
                else -> detailMap.putString(k, v.toString())
            }
        }
        putMap("detail", detailMap)
    }

    companion object {
        const val EVENT_NAME = "dsh-engine-events"
    }
}
