package com.fourteen.aigirlfriend

import android.Manifest
import android.app.AppOpsManager
import android.app.usage.UsageEvents
import android.app.usage.UsageStatsManager
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.location.Geocoder
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.net.ConnectivityManager
import android.os.BatteryManager
import android.os.Bundle
import android.os.Looper
import android.os.PowerManager
import android.os.Process
import android.provider.Settings
import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod

/**
 * JS 桥：设备状态采集（电量 / 位置城市 / 应用使用摘要 / 屏幕与网络 / 稳定设备 ID）。
 * 所有方法 Promise 回 JSON 字符串；任何异常都回 `{"ok":false,"error":...}`，不在原生侧崩溃。
 */
class AgfDeviceContextModule(private val reactContext: ReactApplicationContext) :
    ReactContextBaseJavaModule(reactContext) {

    override fun getName(): String = "AgfDeviceContext"

    @ReactMethod
    fun getBattery(promise: Promise) {
        try {
            val bm = reactContext.getSystemService(Context.BATTERY_SERVICE) as? BatteryManager
            var level = bm?.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY) ?: -1
            val intent: Intent? = reactContext.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
            if (level !in 0..100) {
                val rawLevel = intent?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
                val scale = intent?.getIntExtra(BatteryManager.EXTRA_SCALE, -1) ?: -1
                level = if (rawLevel in 0..100 && scale > 0) (rawLevel * 100 / scale) else rawLevel
            }
            val status = intent?.getIntExtra(
                BatteryManager.EXTRA_STATUS,
                BatteryManager.BATTERY_STATUS_UNKNOWN,
            ) ?: BatteryManager.BATTERY_STATUS_UNKNOWN
            val charging = status == BatteryManager.BATTERY_STATUS_CHARGING ||
                status == BatteryManager.BATTERY_STATUS_FULL
            val tempRaw = intent?.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, -1) ?: -1
            val tempC = if (tempRaw >= 0) tempRaw / 10.0 else null
            promise.resolve(
                JSONObject().apply {
                    put("ok", true)
                    put("level", level.coerceIn(0, 100))
                    put("charging", charging)
                    put("temperature_c", tempC ?: JSONObject.NULL)
                }.toString(),
            )
        } catch (_: Throwable) {
            promise.resolve("{\"ok\":false,\"error\":\"battery_failed\"}")
        }
    }

    @ReactMethod
    fun hasLocationPermission(promise: Promise) {
        try {
            val coarse = PackageManager.PERMISSION_GRANTED == reactContext.checkSelfPermission(
                Manifest.permission.ACCESS_COARSE_LOCATION,
            )
            val fine = PackageManager.PERMISSION_GRANTED == reactContext.checkSelfPermission(
                Manifest.permission.ACCESS_FINE_LOCATION,
            )
            promise.resolve(coarse || fine)
        } catch (_: Throwable) {
            promise.resolve(false)
        }
    }

    @ReactMethod
    fun getLocation(promise: Promise) {
        try {
            val lm = reactContext.getSystemService(Context.LOCATION_SERVICE) as? LocationManager
            if (lm == null) {
                promise.resolve("{\"ok\":false,\"error\":\"location_unavailable\"}")
                return
            }
            val providers = listOf(
                LocationManager.GPS_PROVIDER,
                LocationManager.NETWORK_PROVIDER,
                LocationManager.PASSIVE_PROVIDER,
            )
            var best: Location? = null
            for (p in providers) {
                if (!lm.isProviderEnabled(p)) continue
                val last = lm.getLastKnownLocation(p) ?: continue
                if (best == null || last.time > best!!.time) best = last
            }
            if (best == null) {
                val latch = CountDownLatch(1)
                val holder = arrayOfNulls<Location>(1)
                val listener = object : LocationListener {
                    override fun onLocationChanged(location: Location) {
                        holder[0] = location
                        latch.countDown()
                    }

                    override fun onProviderDisabled(provider: String) {}
                    override fun onProviderEnabled(provider: String) {}
                    override fun onStatusChanged(provider: String?, status: Int, extras: Bundle?) {}
                }
                for (p in providers) {
                    if (lm.isProviderEnabled(p)) {
                        lm.requestSingleUpdate(p, listener, Looper.getMainLooper())
                    }
                }
                latch.await(5, TimeUnit.SECONDS)
                best = holder[0]
            }
            if (best == null) {
                promise.resolve("{\"ok\":false,\"error\":\"location_timeout\"}")
                return
            }
            var city: String? = null
            try {
                val geocoder = Geocoder(reactContext, Locale.getDefault())
                val addresses = geocoder.getFromLocation(best!!.latitude, best!!.longitude, 1)
                if (!addresses.isNullOrEmpty()) {
                    city = addresses[0].locality ?: addresses[0].adminArea
                }
            } catch (_: Throwable) {
                city = null
            }
            promise.resolve(
                JSONObject().apply {
                    put("ok", true)
                    put("lat", best!!.latitude)
                    put("lon", best!!.longitude)
                    put("city", city ?: JSONObject.NULL)
                }.toString(),
            )
        } catch (_: Throwable) {
            promise.resolve("{\"ok\":false,\"error\":\"location_failed\"}")
        }
    }

    /** 使用情况访问授权状态；新旧 API 反射兜底，低版本不崩。 */
    @Suppress("DEPRECATION")
    private fun usageMode(): Int {
        return try {
            val appOps = reactContext.getSystemService(Context.APP_OPS_SERVICE) as AppOpsManager
            val method = AppOpsManager::class.java.getMethod(
                "unsafeCheckOpNoThrow",
                String::class.java,
                Int::class.java,
                String::class.java,
            )
            method.invoke(
                appOps,
                AppOpsManager.OPSTR_GET_USAGE_STATS,
                Process.myUid(),
                reactContext.packageName,
            ) as Int
        } catch (_: Throwable) {
            try {
                val appOps = reactContext.getSystemService(Context.APP_OPS_SERVICE) as AppOpsManager
                appOps.checkOpNoThrow(
                    AppOpsManager.OPSTR_GET_USAGE_STATS,
                    Process.myUid(),
                    reactContext.packageName,
                )
            } catch (_: Throwable) {
                AppOpsManager.MODE_IGNORED
            }
        }
    }

    @ReactMethod
    fun hasUsageAccess(promise: Promise) {
        promise.resolve(usageMode() == AppOpsManager.MODE_ALLOWED)
    }

    @ReactMethod
    fun openUsageSettings() {
        try {
            val intent = Intent(Settings.ACTION_USAGE_ACCESS_SETTINGS).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            reactContext.startActivity(intent)
        } catch (_: Throwable) {
        }
    }

    @ReactMethod
    fun getUsageSummary(hours: Double, promise: Promise) {
        try {
            val um = reactContext.getSystemService(Context.USAGE_STATS_SERVICE) as? UsageStatsManager
            if (um == null) {
                promise.resolve("{\"ok\":false,\"error\":\"usage_unavailable\"}")
                return
            }
            val windowHours = hours.coerceAtLeast(1.0)
            val now = System.currentTimeMillis()
            val start = now - (windowHours * 3600_000L).toLong()

            val fgByPkg = HashMap<String, Long>()
            var totalFg = 0L
            val stats = um.queryUsageStats(UsageStatsManager.INTERVAL_DAILY, start, now)
            for (s in stats) {
                val fg = s.totalTimeInForeground
                if (fg <= 0L) continue
                fgByPkg[s.packageName] = (fgByPkg[s.packageName] ?: 0L) + fg
                totalFg += fg
            }

            val launchesByPkg = HashMap<String, Int>()
            try {
                val events = um.queryEvents(start, now)
                val ev = UsageEvents.Event()
                while (events.hasNextEvent()) {
                    events.getNextEvent(ev)
                    if (ev.eventType == UsageEvents.Event.MOVE_TO_FOREGROUND) {
                        launchesByPkg[ev.packageName] = (launchesByPkg[ev.packageName] ?: 0) + 1
                    }
                }
            } catch (_: Throwable) {
            }

            val pm = reactContext.packageManager
            val top = fgByPkg.entries.sortedByDescending { it.value }.take(8).map { entry ->
                val pkg = entry.key
                val label = try {
                    pm.getApplicationLabel(pm.getApplicationInfo(pkg, 0)).toString()
                } catch (_: Throwable) {
                    pkg
                }
                JSONObject().apply {
                    put("package", pkg)
                    put("label", label)
                    put("minutes", (entry.value / 60_000L).toInt())
                    put("launches", launchesByPkg[pkg] ?: 0)
                }
            }

            promise.resolve(
                JSONObject().apply {
                    put("ok", true)
                    put("window_minutes", windowHours.toInt() * 60)
                    put("total_minutes", (totalFg / 60_000L).toInt())
                    put("top_apps", JSONArray(top))
                }.toString(),
            )
        } catch (_: Throwable) {
            promise.resolve("{\"ok\":false,\"error\":\"usage_failed\"}")
        }
    }

    @ReactMethod
    fun getScreenAndNetwork(promise: Promise) {
        try {
            val pm = reactContext.getSystemService(Context.POWER_SERVICE) as? PowerManager
            val screenOn = pm?.isInteractive ?: false
            val cm = reactContext.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
            var network = "none"
            @Suppress("DEPRECATION")
            val active = cm?.activeNetworkInfo
            if (active != null && active.isConnected) {
                network = if (active.type == ConnectivityManager.TYPE_WIFI) "wifi" else "mobile"
            }
            promise.resolve(
                JSONObject().apply {
                    put("ok", true)
                    put("screen_on", screenOn)
                    put("network", network)
                }.toString(),
            )
        } catch (_: Throwable) {
            promise.resolve("{\"ok\":false,\"error\":\"screen_network_failed\"}")
        }
    }

    @ReactMethod
    fun getDeviceId(promise: Promise) {
        try {
            val id = Settings.Secure.getString(
                reactContext.contentResolver,
                Settings.Secure.ANDROID_ID,
            ) ?: ""
            promise.resolve(id)
        } catch (_: Throwable) {
            promise.resolve("")
        }
    }
}
