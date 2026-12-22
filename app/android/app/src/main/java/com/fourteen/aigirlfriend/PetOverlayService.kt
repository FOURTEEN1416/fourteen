package com.fourteen.aigirlfriend

import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.view.GestureDetector
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.TextView
import kotlin.math.abs
import kotlin.math.min
import kotlin.random.Random

/**
 * 系统桌面宠物悬浮窗（App 外）。
 * 复用 app/assets/pets 同名精灵：res/drawable-nodpi/pet_{character}_{state}.png。
 * 轻点：开心 + 随机台词；双击：回到 App；拖动：移动并记住位置；右上角 ×：关闭。
 */
class PetOverlayService : android.app.Service() {

    companion object {
        const val ACTION_START = "com.fourteen.aigirlfriend.pet.START"
        const val ACTION_UPDATE = "com.fourteen.aigirlfriend.pet.UPDATE"
        const val EXTRA_CHARACTER = "character"
        const val EXTRA_STATE = "state"
        const val EXTRA_TEXT = "text"
        private const val CHANNEL_ID = "agf_pet_overlay"
        private const val NOTIFICATION_ID = 1901

        @Volatile
        var running: Boolean = false
            private set

        @Volatile
        var instance: PetOverlayService? = null
            private set

        private var lastCharacter = "shisi"
        private var lastState = "idle"
        private var lastText = ""
        private var lastX = -1
        private var lastY = -1
    }

    private var windowManager: WindowManager? = null
    private var root: FrameLayout? = null
    private var avatar: ImageView? = null
    private var bubble: TextView? = null
    private var closeBtn: TextView? = null
    private var layoutParams: WindowManager.LayoutParams? = null
    private var gestureDetector: GestureDetector? = null
    private var bobAnimator: android.animation.ObjectAnimator? = null
    private var swayAnimator: android.animation.ObjectAnimator? = null

    // 预渲染眨眼帧：base 帧 + blink 帧（仅 idle/happy 有 blink 帧）。
    private val blinkHandler = Handler(Looper.getMainLooper())
    private var blinkRunnable: Runnable? = null
    private var baseDrawableId = 0
    private var blinkDrawableId = 0

    private val density: Float by lazy { resources.displayMetrics.density }
    private fun dp(v: Int): Int = (v * density + 0.5f).toInt()

    private val happyLines = listOf(
        "嘿嘿，摸摸头～",
        "今天也要开心呀",
        "我在这儿陪你呢",
        "再摸一下嘛",
        "你回来啦，我想你了",
        "有你在，我就很安心",
    )
    private val states = listOf("idle", "happy", "sleep", "read", "listen")

    override fun onCreate() {
        super.onCreate()
        running = true
        windowManager = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        instance = this
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        ensureForeground()
        if (intent != null) {
            intent.getStringExtra(EXTRA_CHARACTER)?.let { if (it.isNotBlank()) lastCharacter = it }
            intent.getStringExtra(EXTRA_STATE)?.let { if (it.isNotBlank()) lastState = it }
            intent.getStringExtra(EXTRA_TEXT)?.let { lastText = it }
        }
        val action = intent?.action ?: ACTION_START
        if (action == "com.fourteen.aigirlfriend.pet.STOP") {
            stopSelf()
            return START_NOT_STICKY
        }
        if (root == null) {
            createOverlay()
        } else {
            applyState(lastCharacter, lastState, lastText)
        }
        return START_STICKY
    }

    private fun ensureForeground() {
        val channel = android.app.NotificationChannel(
            CHANNEL_ID,
            "桌面宠物",
            android.app.NotificationManager.IMPORTANCE_LOW,
        )
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as android.app.NotificationManager
        if (nm.getNotificationChannel(CHANNEL_ID) == null) nm.createNotificationChannel(channel)
        val notif = android.app.Notification.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_menu_info_details)
            .setContentTitle("桌宠在桌面上陪着你")
            .setContentText("轻点互动 · 双击回到唯一的你")
            .setOngoing(true)
            .build()
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(NOTIFICATION_ID, notif, android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        } else {
            startForeground(NOTIFICATION_ID, notif)
        }
    }

    private fun createOverlay() {
        val wm = windowManager ?: return
        val container = FrameLayout(this)
        val column = android.widget.LinearLayout(this).apply {
            orientation = android.widget.LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
        }

        // 气泡（头顶）
        val bubbleView = TextView(this).apply {
            setTextColor(Color.parseColor("#2D2B27"))
            textSize = 12f
            maxLines = 2
            gravity = Gravity.CENTER
            setPadding(dp(10), dp(6), dp(10), dp(6))
            background = GradientDrawable().apply {
                cornerRadius = dp(12).toFloat()
                setColor(Color.parseColor("#FFFDF9"))
                setStroke(dp(1), Color.parseColor("#E5DFD2"))
            }
            visibility = if (lastText.isBlank()) View.GONE else View.VISIBLE
            text = lastText
        }
        column.addView(
            bubbleView,
            android.widget.LinearLayout.LayoutParams(
                android.widget.LinearLayout.LayoutParams.WRAP_CONTENT,
                android.widget.LinearLayout.LayoutParams.WRAP_CONTENT,
            ).apply { bottomMargin = dp(2) },
        )
        bubble = bubbleView

        // 立绘 + 落影 + 关闭按钮
        val spriteWrap = FrameLayout(this)
        val shadowView = View(this).apply {
            background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(Color.argb(36, 45, 43, 39))
            }
        }
        spriteWrap.addView(
            shadowView,
            FrameLayout.LayoutParams(dp(78), dp(14), Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL),
        )
        val img = ImageView(this).apply {
            adjustViewBounds = true
            scaleType = ImageView.ScaleType.FIT_CENTER
        }
        spriteWrap.addView(
            img,
            FrameLayout.LayoutParams(dp(112), dp(148)),
        )
        avatar = img

        val close = TextView(this).apply {
            text = "×"
            textSize = 14f
            gravity = Gravity.CENTER
            setTextColor(Color.parseColor("#FFFDF9"))
            background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(Color.parseColor("#8A4F39"))
            }
            alpha = 0.85f
            contentDescription = "关闭桌宠"
            setOnClickListener { stopSelf() }
        }
        spriteWrap.addView(
            close,
            FrameLayout.LayoutParams(dp(26), dp(26), Gravity.TOP or Gravity.END).apply {
                topMargin = dp(10)
                marginEnd = 0
            },
        )
        closeBtn = close
        column.addView(
            spriteWrap,
            android.widget.LinearLayout.LayoutParams(
                android.widget.LinearLayout.LayoutParams.WRAP_CONTENT,
                android.widget.LinearLayout.LayoutParams.WRAP_CONTENT,
            ),
        )
        container.addView(column)
        root = container

        val type = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
        } else {
            @Suppress("DEPRECATION")
            WindowManager.LayoutParams.TYPE_PHONE
        }
        val dm = resources.displayMetrics
        val defaultX = dm.widthPixels - dp(124)
        val defaultY = (dm.heightPixels * 0.68f).toInt()
        val lp = WindowManager.LayoutParams(
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            type,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN or
                WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = if (lastX >= 0) lastX else defaultX
            y = if (lastY >= 0) lastY else defaultY
        }
        layoutParams = lp
        applyState(lastCharacter, lastState, lastText)
        setupTouch(container)
        try {
            wm.addView(container, lp)
        } catch (_: Throwable) {
            stopSelf()
            return
        }
        // 呼吸 + 轻微摇摆（纯原生属性动画，低开销）
        bobAnimator = android.animation.ObjectAnimator.ofFloat(img, "translationY", 0f, -dp(4).toFloat()).apply {
            duration = 1800
            repeatCount = android.animation.ValueAnimator.INFINITE
            repeatMode = android.animation.ValueAnimator.REVERSE
        }
        swayAnimator = android.animation.ObjectAnimator.ofFloat(spriteWrap, "rotation", -1.6f, 1.6f).apply {
            duration = 2600
            repeatCount = android.animation.ValueAnimator.INFINITE
            repeatMode = android.animation.ValueAnimator.REVERSE
        }
        bobAnimator?.start()
        swayAnimator?.start()
    }

    private fun applyState(character: String, state: String, text: String) {
        val safeChar = if (character in listOf("shisi", "alan", "xiaoman", "generic")) character else "shisi"
        val safeState = if (state in states) state else "idle"
        baseDrawableId = resolveDrawable(safeChar, safeState).let {
            if (it != 0) it else resolveDrawable("generic", "idle")
        }
        blinkDrawableId = resolveBlinkDrawable(safeChar, safeState)
        avatar?.let { iv ->
            if (baseDrawableId != 0) iv.setImageResource(baseDrawableId)
        }
        bubble?.let { tv ->
            if (text.isBlank()) tv.visibility = View.GONE else {
                tv.visibility = View.VISIBLE
                tv.text = text
            }
        }
        // 睡觉/看书时动作更慢，开心时轻微弹一下
        bobAnimator?.let { it.duration = if (safeState == "sleep" || safeState == "read") 2800 else 1800 }
        if (safeState == "happy") {
            avatar?.let { iv ->
                iv.animate().scaleX(1.06f).scaleY(1.06f).setDuration(160)
                    .withEndAction { iv.animate().scaleX(1f).scaleY(1f).setDuration(220).start() }.start()
            }
        }
        scheduleBlink()
    }

    private fun resolveDrawable(character: String, state: String): Int {
        val pkg = packageName
        val candidates = arrayOf(
            "pet_${character}_${state}",
            "pet_${character}_idle",
            "pet_generic_idle",
        )
        for (name in candidates) {
            val id = resources.getIdentifier(name, "drawable", pkg)
            if (id != 0) return id
        }
        return 0
    }

    /** 闭眼预渲染帧；该状态无 blink 帧时回落 0（不叠闭眼层）。 */
    private fun resolveBlinkDrawable(character: String, state: String): Int {
        val pkg = packageName
        val id = resources.getIdentifier("pet_${character}_${state}_blink", "drawable", pkg)
        return if (id != 0) id else 0
    }

    // 眨眼：随机 2–5s 闭眼 120ms，Handler 定时切帧；无 blink 帧不启动。
    private fun scheduleBlink() {
        blinkRunnable?.let { blinkHandler.removeCallbacks(it) }
        if (blinkDrawableId == 0 || avatar == null) return
        val delay: Long = (2000 + Random.nextInt(3000)).toLong()
        val runnable = Runnable {
            avatar?.let { iv ->
                iv.setImageResource(blinkDrawableId)
                blinkHandler.postDelayed({ iv.setImageResource(baseDrawableId) }, 120L)
            }
            scheduleBlink()
        }
        blinkRunnable = runnable
        blinkHandler.postDelayed(runnable, delay)
    }

    private fun setupTouch(container: FrameLayout) {
        val slop = dp(8)
        var downRawX = 0f
        var downRawY = 0f
        var startX = 0
        var startY = 0
        var dragging = false

        gestureDetector = GestureDetector(this, object : GestureDetector.SimpleOnGestureListener() {
            override fun onSingleTapConfirmed(e: MotionEvent): Boolean {
                // 轻点身体：开心 + 随机台词（避开关闭按钮，由按钮自己的 click 处理）
                val line = happyLines[Random.nextInt(happyLines.size)]
                lastState = "happy"
                lastText = line
                applyState(lastCharacter, "happy", line)
                Handler(Looper.getMainLooper()).postDelayed({
                    if (!dragging && lastState == "happy") {
                        lastState = "idle"
                        lastText = ""
                        applyState(lastCharacter, "idle", "")
                    }
                }, 2600L)
                return true
            }

            override fun onDoubleTap(e: MotionEvent): Boolean {
                val launch = packageManager.getLaunchIntentForPackage(packageName)
                if (launch != null) {
                    launch.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK or android.content.Intent.FLAG_ACTIVITY_SINGLE_TOP)
                    try {
                        startActivity(launch)
                    } catch (_: Throwable) {
                    }
                }
                return true
            }

            override fun onLongPress(e: MotionEvent) {
                // 长按：切换一个状态（idle → sleep → read → listen → happy → idle）
                val idx = states.indexOf(lastState).coerceAtLeast(0)
                val next = states[(idx + 1) % states.size]
                lastState = next
                lastText = when (next) {
                    "sleep" -> "我打个盹儿…"
                    "read" -> "我看会儿书"
                    "listen" -> "放首歌听听"
                    "happy" -> "嘿嘿～"
                    else -> ""
                }
                applyState(lastCharacter, next, lastText)
            }
        })

        container.setOnTouchListener { _, ev ->
            when (ev.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    downRawX = ev.rawX
                    downRawY = ev.rawY
                    startX = layoutParams?.x ?: 0
                    startY = layoutParams?.y ?: 0
                    dragging = false
                }
                MotionEvent.ACTION_MOVE -> {
                    val dx = ev.rawX - downRawX
                    val dy = ev.rawY - downRawY
                    if (!dragging && (abs(dx) > slop || abs(dy) > slop)) dragging = true
                    if (dragging) {
                        val lp = layoutParams ?: return@setOnTouchListener true
                        val dm = resources.displayMetrics
                        lp.x = (startX + dx.toInt()).coerceIn(0, (dm.widthPixels - dp(60)).coerceAtLeast(0))
                        lp.y = (startY + dy.toInt()).coerceIn(dp(24), (dm.heightPixels - dp(120)).coerceAtLeast(dp(24)))
                        root?.let { windowManager?.updateViewLayout(it, lp) }
                        lastX = lp.x
                        lastY = lp.y
                    }
                }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    if (dragging) {
                        layoutParams?.let { lp ->
                            val dm = resources.displayMetrics
                            // 松手吸附左右边缘
                            val margin = dp(10)
                            lp.x = if (lp.x + dp(56) < dm.widthPixels / 2) margin else dm.widthPixels - dp(112) - margin
                            lastX = lp.x
                            root?.let { windowManager?.updateViewLayout(it, lp) }
                        }
                        dragging = false
                        return@setOnTouchListener true
                    }
                }
            }
            gestureDetector?.onTouchEvent(ev)
            true
        }
    }

    override fun onDestroy() {
        running = false
        instance = null
        blinkRunnable?.let { blinkHandler.removeCallbacks(it) }
        blinkRunnable = null
        bobAnimator?.cancel()
        swayAnimator?.cancel()
        root?.let { r ->
            try {
                windowManager?.removeView(r)
            } catch (_: Throwable) {
            }
        }
        root = null
        avatar = null
        bubble = null
        closeBtn = null
        // 通知 JS 关闭悬浮窗（事件 + 标志位双保险），回写 systemOverlay=false。
        PetOverlayModule.markClosed()
        PetOverlayModule.emitClosed()
        super.onDestroy()
    }

    override fun onBind(intent: android.content.Intent?): android.os.IBinder? = null
}