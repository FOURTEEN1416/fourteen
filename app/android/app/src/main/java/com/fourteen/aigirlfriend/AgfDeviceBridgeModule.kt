package com.fourteen.aigirlfriend

import android.content.ComponentName
import android.content.Intent
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.text.TextUtils
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod

/** JS 桥：设备级能力（读屏 / 点按 / 输入 / 返回 / 打开 App），依赖 AgfAccessibilityService。 */
class AgfDeviceBridgeModule(private val reactContext: ReactApplicationContext) :
    ReactContextBaseJavaModule(reactContext) {

    override fun getName(): String = "AgfDeviceBridge"

    private fun isServiceEnabled(): Boolean {
        return try {
            val expected = ComponentName(reactContext, AgfAccessibilityService::class.java)
            val flat = expected.flattenToString()
            val short = expected.flattenToShortString()
            val enabled = Settings.Secure.getString(
                reactContext.contentResolver,
                Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES,
            ) ?: ""
            val splitter = TextUtils.SimpleStringSplitter(':')
            splitter.setString(enabled)
            while (splitter.hasNext()) {
                val item = splitter.next()
                if (item.equals(flat, ignoreCase = true) || item.equals(short, ignoreCase = true)) {
                    return true
                }
            }
            AgfAccessibilityService.instance != null
        } catch (_: Throwable) {
            AgfAccessibilityService.instance != null
        }
    }

    @ReactMethod
    fun isEnabled(promise: Promise) {
        promise.resolve(isServiceEnabled())
    }

    @ReactMethod
    fun openSettings() {
        try {
            val intent = Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            reactContext.startActivity(intent)
        } catch (_: Throwable) {
        }
    }

    @ReactMethod
    fun dumpScreen(promise: Promise) {
        Handler(Looper.getMainLooper()).post {
            try {
                val svc = AgfAccessibilityService.instance
                if (svc == null || !isServiceEnabled()) {
                    promise.resolve("{\"ok\":false,\"error\":\"accessibility_disabled\"}")
                } else {
                    promise.resolve(svc.captureScreen().toString())
                }
            } catch (e: Throwable) {
                promise.resolve("{\"ok\":false,\"error\":\"" + (e.message ?: "capture_failed").replace("\"", "") + "\"}")
            }
        }
    }

    @ReactMethod
    fun tap(x: Double, y: Double, promise: Promise) {
        Handler(Looper.getMainLooper()).post {
            val svc = AgfAccessibilityService.instance
            if (svc == null) {
                promise.resolve(false)
                return@post
            }
            svc.tapAt(x.toFloat(), y.toFloat()) { ok -> promise.resolve(ok) }
        }
    }

    @ReactMethod
    fun inputText(text: String, promise: Promise) {
        Handler(Looper.getMainLooper()).post {
            try {
                val svc = AgfAccessibilityService.instance
                promise.resolve(svc != null && svc.setText(text))
            } catch (_: Throwable) {
                promise.resolve(false)
            }
        }
    }

    @ReactMethod
    fun back(promise: Promise) {
        Handler(Looper.getMainLooper()).post {
            try {
                val svc = AgfAccessibilityService.instance
                promise.resolve(svc != null && svc.goBack())
            } catch (_: Throwable) {
                promise.resolve(false)
            }
        }
    }

    @ReactMethod
    fun openApp(packageName: String, promise: Promise) {
        try {
            val launch = reactContext.packageManager.getLaunchIntentForPackage(packageName)
            if (launch == null) {
                promise.resolve(false)
                return
            }
            launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            reactContext.startActivity(launch)
            promise.resolve(true)
        } catch (_: Throwable) {
            promise.resolve(false)
        }
    }
}