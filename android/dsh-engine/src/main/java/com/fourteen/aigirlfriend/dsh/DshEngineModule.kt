package com.fourteen.aigirlfriend.dsh

import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.bridge.ReadableMap
import com.facebook.react.bridge.WritableMap
import com.facebook.react.modules.core.DeviceEventManagerModule
import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.util.concurrent.ConcurrentHashMap
import kotlin.concurrent.thread

/**
 * RN 原生模块 `DshEngine`：start/stop/status/installRuntime；任务 submit/approve/cancel；
 * 事件 `dsh-engine-events` 携带 {taskId, type, payloadJson, approvalId?}。
 */
class DshEngineModule(
    private val reactContext: ReactApplicationContext
) : ReactContextBaseJavaModule(reactContext) {

    private val engine = DshEngine(reactContext)
    private val device = DshDeviceControl(engine)
    private val streams = ConcurrentHashMap<String, Boolean>()

    override fun getName(): String = "DshEngine"

    private fun bg(code: String, p: Promise, block: () -> Unit) {
        thread(name = "dsh-bg") {
            runCatching(block).onFailure { p.reject(code, it.message, it) }
        }
    }

    private fun ready(p: Promise): Boolean {
        val s = engine.status()
        if (s.state == "ready") return true
        p.reject("ENGINE_NOT_READY", s.reason ?: "engine not ready")
        return false
    }

    @ReactMethod
    fun start(p: Promise): Unit { bg("START_FAILED", p) { p.resolve(engine.start().toMap()) } }

    @ReactMethod
    fun stop(p: Promise): Unit { bg("STOP_FAILED", p) { p.resolve(engine.stop().toMap()) } }

    @ReactMethod
    fun status(p: Promise): Unit { bg("STATUS_FAILED", p) { p.resolve(engine.status().toMap()) } }

    @ReactMethod
    fun installRuntime(p: Promise): Unit {
        bg("INSTALL_FAILED", p) {
            val map = Arguments.createMap()
            map.putBoolean("ok", engine.installRuntime())
            map.putString("reason", engine.status().reason)
            p.resolve(map)
        }
    }

    @ReactMethod
    fun submit(options: ReadableMap, promise: Promise) {
        if (!ready(promise)) return
        val sessionId = if (options.hasKey("sessionId")) options.getString("sessionId") ?: "" else ""
        val text = if (options.hasKey("text")) options.getString("text") ?: "" else ""
        if (sessionId.isBlank() || text.isBlank()) {
            promise.reject("BAD_ARGS", "sessionId and text required")
            return
        }
        bg("SUBMIT_FAILED", promise) {
            val body = JSONObject().put("session_id", sessionId).put("text", text).toString()
            val result = postJson("/aiy/task", body)
            startEventStream(sessionId)
            promise.resolve(Arguments.createMap().apply {
                putString("taskId", result.optString("task_id", sessionId))
                putString("state", result.optString("state", "running"))
            })
        }
    }

    @ReactMethod
    fun approve(sessionId: String?, approvalId: String?, decision: String?, promise: Promise) {
        if (sessionId.isNullOrBlank() || approvalId.isNullOrBlank()) {
            promise.reject("BAD_ARGS", "sessionId and approvalId required")
            return
        }
        if (!ready(promise)) return
        bg("APPROVE_FAILED", promise) {
            val body = JSONObject().put("session_id", sessionId).put("approval_id", approvalId)
                .put("decision", decision ?: "reject").toString()
            val result = postJson("/aiy/approve", body)
            promise.resolve(Arguments.createMap().apply {
                putBoolean("ok", result.optBoolean("ok", true))
                putString("decision", result.optString("decision", decision ?: "reject"))
            })
        }
    }

    @ReactMethod
    fun cancel(sessionId: String?, promise: Promise) {
        if (sessionId.isNullOrBlank()) {
            promise.reject("BAD_ARGS", "sessionId required")
            return
        }
        if (!ready(promise)) return
        bg("CANCEL_FAILED", promise) {
            val result = postJson("/aiy/cancel", JSONObject().put("session_id", sessionId).toString())
            promise.resolve(Arguments.createMap().apply {
                putBoolean("ok", result.optBoolean("ok", true))
                putString("state", result.optString("state", "cancelled"))
            })
        }
    }

    private fun startEventStream(sessionId: String) {
        if (streams.putIfAbsent(sessionId, true) != null) return
        thread(name = "dsh-sse-$sessionId") {
            var conn: HttpURLConnection? = null
            try {
                val url = URL("http://127.0.0.1:3080/aiy/events?session_id=${URLEncoder.encode(sessionId, "UTF-8")}")
                conn = url.openConnection() as HttpURLConnection
                conn.setRequestProperty("Authorization", "Bearer ${engine.token}")
                conn.setRequestProperty("Accept", "text/event-stream")
                conn.connectTimeout = 3000; conn.readTimeout = 0
                BufferedReader(InputStreamReader(conn.inputStream, Charsets.UTF_8)).use { reader ->
                    var eventName = "message"; val data = StringBuilder()
                    while (true) {
                        val line = reader.readLine() ?: break
                        when {
                            line.startsWith("event:") -> eventName = line.substringAfter(":").trim()
                            line.startsWith("data:") -> data.appendLine(line.substringAfter(":").trim())
                            line.isBlank() -> {
                                if (data.isNotEmpty()) {
                                    emitEvent(sessionId, eventName, data.toString().trimEnd())
                                    data.setLength(0); eventName = "message"
                                }
                            }
                        }
                    }
                }
            } catch (e: Exception) {
                emitEvent(sessionId, "error", JSONObject()
                    .put("code", "STREAM_CLOSED").put("message", e.message ?: "stream closed").toString())
            } finally { conn?.disconnect(); streams.remove(sessionId) }
        }
    }

    private fun emitEvent(sessionId: String, type: String, payloadJson: String) {
        val map = Arguments.createMap().apply {
            putString("taskId", sessionId); putString("type", type); putString("payloadJson", payloadJson)
            runCatching { JSONObject(payloadJson).optString("approval_id", "") }
                .getOrNull()?.takeIf { it.isNotBlank() }?.let { putString("approvalId", it) }
        }
        reactContext.getJSModule(DeviceEventManagerModule.RCTDeviceEventEmitter::class.java).emit(EVENT_NAME, map)
    }

    private fun postJson(path: String, body: String): JSONObject {
        var conn: HttpURLConnection? = null
        try {
            conn = URL("http://127.0.0.1:3080$path").openConnection() as HttpURLConnection
            conn.requestMethod = "POST"; conn.doOutput = true
            conn.connectTimeout = 3000; conn.readTimeout = 5000
            conn.setRequestProperty("Content-Type", "application/json; charset=utf-8")
            conn.setRequestProperty("Authorization", "Bearer ${engine.token}")
            conn.outputStream.use { it.write(body.toByteArray(Charsets.UTF_8)) }
            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val text = stream?.bufferedReader()?.use { it.readText() } ?: ""
            if (code !in 200..299) throw RuntimeException("HTTP $code: $text")
            return if (text.isBlank()) JSONObject() else JSONObject(text)
        } finally { conn?.disconnect() }
    }

    // ---- 设备 ----

    @ReactMethod fun screen(p: Promise): Unit { bg("DEVICE_FAILED", p) { p.resolve(device.screen().toMap()) } }
    @ReactMethod fun tap(x: Double, y: Double, p: Promise): Unit {
        bg("DEVICE_FAILED", p) { p.resolve(device.tap(x.toFloat(), y.toFloat()).toMap()) }
    }
    @ReactMethod fun type(text: String, p: Promise): Unit {
        bg("DEVICE_FAILED", p) { p.resolve(device.type(text).toMap()) }
    }
    @ReactMethod fun back(p: Promise): Unit { bg("DEVICE_FAILED", p) { p.resolve(device.back().toMap()) } }
    @ReactMethod fun openApp(packageName: String, p: Promise): Unit {
        bg("DEVICE_FAILED", p) { p.resolve(device.openApp(packageName).toMap()) }
    }

    // ---- 映射 ----

    private fun DshEngineStatus.toMap(): WritableMap = Arguments.createMap().apply {
        putString("state", state); putString("endpoint", endpoint)
        putBoolean("runtimeInstalled", runtimeInstalled)
        putString("reason", reason); putString("version", version)
    }

    private fun DeviceActionResult.toMap(): WritableMap = Arguments.createMap().apply {
        putBoolean("ok", ok); putString("error", error)
        val detail = Arguments.createMap()
        this@toMap.detail.forEach { (k, v) ->
            when (v) {
                null -> detail.putNull(k)
                is Boolean -> detail.putBoolean(k, v)
                is Number -> detail.putDouble(k, v.toDouble())
                is String -> detail.putString(k, v)
                else -> detail.putString(k, v.toString())
            }
        }
        putMap("detail", detail)
    }

    companion object {
        const val EVENT_NAME = "dsh-engine-events"
    }
}
