package com.fourteen.aigirlfriend.dsh

import android.accessibilityservice.AccessibilityService
import android.content.Intent
import org.json.JSONArray
import org.json.JSONObject

/**
 * 设备操控通道（screen / tap / type / back / openApp）。反射调用已授权宿主无障碍服务；
 * 无授权时返回结构化错误，不抛未捕获异常。
 */
data class DeviceActionResult(
    val ok: Boolean, val error: String? = null, val detail: Map<String, Any?> = emptyMap()
)

class DshDeviceControl(private val engine: DshEngine) {

    private fun service(): AccessibilityService? = try {
        val companion = Class.forName("com.fourteen.aigirlfriend.AgfAccessibilityService")
            .getField("Companion").get(null)
        companion.javaClass.getField("instance").get(companion) as? AccessibilityService
    } catch (_: Throwable) { null }

    fun screen(): DeviceActionResult {
        val svc = service() ?: return noA11y()
        return try {
            val result = svc.javaClass.getMethod("captureScreen", Int::class.javaPrimitiveType)
                .invoke(svc, 120) as JSONObject
            if (result.optBoolean("ok", false)) DeviceActionResult(true, null, mapOf(
                "package" to result.optString("package", ""),
                "nodes" to jsonToAny(result.optJSONArray("nodes") ?: JSONArray())
            )) else DeviceActionResult(false, result.optString("error", "capture_failed"))
        } catch (e: Throwable) { DeviceActionResult(false, e.message ?: "capture_failed") }
    }

    fun tap(x: Float, y: Float): DeviceActionResult {
        val svc = service() ?: return noA11y()
        return try {
            val latch = java.util.concurrent.CountDownLatch(1)
            val result = java.util.concurrent.atomic.AtomicBoolean(false)
            val cb = object : kotlin.jvm.functions.Function1<Boolean, Unit> {
                override fun invoke(p1: Boolean) { result.set(p1); latch.countDown() }
            }
            svc.javaClass.getMethod("tapAt", Float::class.javaPrimitiveType, Float::class.javaPrimitiveType,
                kotlin.jvm.functions.Function1::class.java).invoke(svc, x, y, cb)
            val completed = latch.await(1200, java.util.concurrent.TimeUnit.MILLISECONDS)
            val ok = completed && result.get()
            DeviceActionResult(ok, if (ok) null else if (completed) "tap_failed" else "tap_timeout",
                mapOf("x" to x, "y" to y))
        } catch (e: Throwable) { DeviceActionResult(false, e.message ?: "tap_failed") }
    }

    fun type(text: String): DeviceActionResult {
        val svc = service() ?: return noA11y()
        return try {
            val ok = svc.javaClass.getMethod("setText", String::class.java).invoke(svc, text) as Boolean
            DeviceActionResult(ok, if (ok) null else "no_focused_editable")
        } catch (e: Throwable) { DeviceActionResult(false, e.message ?: "type_failed") }
    }

    fun back(): DeviceActionResult {
        val svc = service() ?: return noA11y()
        return try {
            val ok = svc.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK)
            DeviceActionResult(ok, if (ok) null else "back_failed")
        } catch (e: Throwable) { DeviceActionResult(false, e.message ?: "back_failed") }
    }

    fun openApp(packageName: String): DeviceActionResult {
        return try {
            val target = if (packageName == "settings") "com.android.settings" else packageName
            val intent = engine.appContext.packageManager.getLaunchIntentForPackage(target)
                ?: return DeviceActionResult(false, "app_not_found", mapOf("package" to target))
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            engine.appContext.startActivity(intent)
            DeviceActionResult(true, null, mapOf("package" to target))
        } catch (e: Throwable) { DeviceActionResult(false, e.message ?: "open_failed") }
    }

    private fun noA11y(): DeviceActionResult =
        DeviceActionResult(false, "a11y_not_enabled", mapOf("hint" to "请在系统无障碍中开启唯一的你服务"))

    private fun jsonToAny(value: Any?): Any? = when (value) {
        null, JSONObject.NULL -> null
        is JSONObject -> value.keys().asSequence().associateWith { jsonToAny(value.opt(it)) }
        is JSONArray -> (0 until value.length()).map { jsonToAny(value.opt(it)) }
        else -> value
    }
}
