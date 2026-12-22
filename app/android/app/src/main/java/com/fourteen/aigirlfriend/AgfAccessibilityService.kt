package com.fourteen.aigirlfriend

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.graphics.Path
import android.os.Bundle
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import org.json.JSONArray
import org.json.JSONObject

/**
 * 手机操控桥（L3 设备级原型）：读屏 / 点按 / 输入 / 返回。
 * 仅在用户于系统「无障碍」中手动开启本服务后生效；所有调用都经过 Agent 工具权限中心审批。
 */
class AgfAccessibilityService : AccessibilityService() {

    companion object {
        @Volatile
        var instance: AgfAccessibilityService? = null
            private set
    }

    override fun onServiceConnected() {
        super.onServiceConnected()
        instance = this
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        // 事件只做活跃度；读屏时实时抓取 rootInActiveWindow，避免缓存旧屏。
    }

    override fun onInterrupt() {
    }

    override fun onDestroy() {
        instance = null
        super.onDestroy()
    }

    private fun collectNodes(
        node: AccessibilityNodeInfo?,
        out: JSONArray,
        depth: Int,
        counter: IntArray,
        maxNodes: Int,
    ) {
        if (node == null || depth > 18 || counter[0] >= maxNodes) return
        val text = node.text?.toString()?.trim().orEmpty()
        val desc = node.contentDescription?.toString()?.trim().orEmpty()
        val className = node.className?.toString().orEmpty()
        if (text.isNotEmpty() || desc.isNotEmpty() || node.isEditable) {
            val rect = android.graphics.Rect()
            node.getBoundsInScreen(rect)
            val obj = JSONObject()
            obj.put("text", text.take(120))
            obj.put("desc", desc.take(120))
            obj.put("class", className.substringAfterLast('.'))
            obj.put("editable", node.isEditable)
            obj.put("clickable", node.isClickable)
            obj.put("bounds", JSONArray().put(rect.left).put(rect.top).put(rect.right).put(rect.bottom))
            out.put(obj)
            counter[0] += 1
        }
        for (i in 0 until node.childCount) {
            if (counter[0] >= maxNodes) break
            collectNodes(node.getChild(i), out, depth + 1, counter, maxNodes)
        }
    }

    fun captureScreen(maxNodes: Int = 100): JSONObject {
        val result = JSONObject()
        return try {
            val root = rootInActiveWindow
            if (root == null) {
                result.put("ok", false)
                result.put("error", "no_active_window")
                result
            } else {
                val nodes = JSONArray()
                collectNodes(root, nodes, 0, intArrayOf(0), maxNodes)
                result.put("ok", true)
                result.put("package", root.packageName?.toString().orEmpty())
                result.put("nodes", nodes)
                result
            }
        } catch (e: Throwable) {
            result.put("ok", false)
            result.put("error", e.message ?: "capture_failed")
            result
        }
    }

    private fun findFocusedEditable(root: AccessibilityNodeInfo?): AccessibilityNodeInfo? {
        if (root == null) return null
        val focused = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
        if (focused != null && focused.isEditable) return focused
        if (root.isEditable) return root
        for (i in 0 until root.childCount) {
            val found = findFocusedEditable(root.getChild(i))
            if (found != null) return found
        }
        return null
    }

    fun setText(text: String): Boolean {
        return try {
            val root = rootInActiveWindow ?: return false
            val target = findFocusedEditable(root) ?: return false
            val args = Bundle()
            args.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text)
            target.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)
        } catch (_: Throwable) {
            false
        }
    }

    fun tapAt(x: Float, y: Float, callback: (Boolean) -> Unit) {
        try {
            val path = Path().apply { moveTo(x, y) }
            val gesture = GestureDescription.Builder()
                .addStroke(GestureDescription.StrokeDescription(path, 0, 60))
                .build()
            val ok = dispatchGesture(
                gesture,
                object : GestureResultCallback() {
                    override fun onCompleted(gestureDescription: GestureDescription?) {
                        callback(true)
                    }

                    override fun onCancelled(gestureDescription: GestureDescription?) {
                        callback(false)
                    }
                },
                null,
            )
            if (!ok) callback(false)
        } catch (_: Throwable) {
            callback(false)
        }
    }

    fun goBack(): Boolean = try {
        performGlobalAction(GLOBAL_ACTION_BACK)
    } catch (_: Throwable) {
        false
    }
}