package com.fourteen.aigirlfriend

import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.core.content.ContextCompat
import com.facebook.react.modules.core.DeviceEventManagerModule
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.bridge.ReadableMap

/** JS 桥：控制 Android 系统桌面悬浮窗（PetOverlayService）。 */
class PetOverlayModule(private val reactContext: ReactApplicationContext) :
    ReactContextBaseJavaModule(reactContext) {

    companion object {
        /** 关闭事件名（与 JS PET_OVERLAY_CLOSED_EVENT 对齐）。 */
        const val EVENT_CLOSED = "AgfPetOverlayClosed"
        private const val PREFS_NAME = "agf_pet_overlay"
        private const val KEY_CLOSED = "overlay_closed"

        @Volatile
        private var appContext: ReactApplicationContext? = null

        /** Service 无 ReactContext 时经此单例向 JS 发关闭事件。 */
        fun emitClosed() {
            val ctx = appContext ?: return
            try {
                ctx.getJSModule(DeviceEventManagerModule.RCTDeviceEventEmitter::class.java)
                    ?.emit(EVENT_CLOSED, null)
            } catch (_: Throwable) {
                /* React 上下文未就绪：忽略，前台标志位兜底 */
            }
        }

        fun markClosed() {
            appContext?.getSharedPreferences(PREFS_NAME, android.content.Context.MODE_PRIVATE)
                ?.edit()?.putBoolean(KEY_CLOSED, true)?.apply()
        }
    }

    init {
        appContext = reactContext
    }

    override fun getName(): String = "AgfPetOverlay"

    private fun canDrawOverlays(): Boolean {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            Settings.canDrawOverlays(reactContext)
        } else {
            true
        }
    }

    @ReactMethod
    fun hasPermission(promise: Promise) {
        promise.resolve(canDrawOverlays())
    }

    @ReactMethod
    fun openSettings() {
        try {
            val intent = Intent(
                Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                Uri.parse("package:${reactContext.packageName}"),
            ).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            reactContext.startActivity(intent)
        } catch (_: Throwable) {
            try {
                val intent = Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION).apply {
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                }
                reactContext.startActivity(intent)
            } catch (_: Throwable) {
            }
        }
    }

    private fun buildIntent(action: String, options: ReadableMap?): Intent {
        return Intent(reactContext, PetOverlayService::class.java).apply {
            this.action = action
            options?.let { map ->
                if (map.hasKey("character") && !map.isNull("character")) {
                    putExtra(PetOverlayService.EXTRA_CHARACTER, map.getString("character"))
                }
                if (map.hasKey("state") && !map.isNull("state")) {
                    putExtra(PetOverlayService.EXTRA_STATE, map.getString("state"))
                }
                if (map.hasKey("text") && !map.isNull("text")) {
                    putExtra(PetOverlayService.EXTRA_TEXT, map.getString("text"))
                }
            }
        }
    }

    @ReactMethod
    fun start(options: ReadableMap?, promise: Promise) {
        if (!canDrawOverlays()) {
            promise.resolve(false)
            return
        }
        try {
            val intent = buildIntent(PetOverlayService.ACTION_START, options)
            ContextCompat.startForegroundService(reactContext, intent)
            promise.resolve(true)
        } catch (e: Throwable) {
            promise.reject("PET_OVERLAY_START_FAILED", e.message, e)
        }
    }

    @ReactMethod
    fun update(options: ReadableMap?) {
        if (!canDrawOverlays() || !PetOverlayService.running) return
        try {
            val intent = buildIntent(PetOverlayService.ACTION_UPDATE, options)
            reactContext.startService(intent)
        } catch (_: Throwable) {
        }
    }

    @ReactMethod
    fun stop(promise: Promise) {
        try {
            reactContext.stopService(Intent(reactContext, PetOverlayService::class.java))
            promise.resolve(true)
        } catch (_: Throwable) {
            promise.resolve(false)
        }
    }

    @ReactMethod
    fun isRunning(promise: Promise) {
        promise.resolve(PetOverlayService.running)
    }

    /** 读取并清除「悬浮窗被关闭」标志位；事件丢失时的前台兜底。 */
    @ReactMethod
    fun consumeClosed(promise: Promise) {
        try {
            val prefs = reactContext.getSharedPreferences(PREFS_NAME, android.content.Context.MODE_PRIVATE)
            val closed = prefs.getBoolean(KEY_CLOSED, false)
            prefs.edit().remove(KEY_CLOSED).apply()
            promise.resolve(closed)
        } catch (_: Throwable) {
            promise.resolve(false)
        }
    }
}