package com.fourteen.aigirlfriend.stage

import android.content.Context
import android.graphics.PixelFormat
import android.opengl.GLSurfaceView
import android.view.MotionEvent
import kotlin.math.abs

/**
 * 立绘舞台 GLSurfaceView：水平拖动驱动头部 3D 转向与光源方向，纵向滑动交还外层 ScrollView；
 * 轻点触发摸头跳跃与眨眼微笑。默认非 ZOrderOnTop，RN 悬浮文字兄弟节点可正常盖在舞台上方。
 */
class AgfStageView(context: Context) : GLSurfaceView(context) {

  private val stageRenderer = AgfStageRenderer(context.applicationContext)
  private var resumed = false
  private var downX = 0f
  private var downY = 0f
  private var downTime = 0L
  private var horizontalDrag = false

  init {
    setEGLContextClientVersion(2)
    preserveEGLContextOnPause = true
    setEGLConfigChooser(8, 8, 8, 0, 16, 0)
    holder.setFormat(PixelFormat.RGBA_8888)
    setRenderer(stageRenderer)
    renderMode = RENDERMODE_CONTINUOUSLY
    isClickable = true
  }

  private fun safeResume() {
    if (!resumed) {
      resumed = true
      onResume()
    }
  }

  private fun safePause() {
    if (resumed) {
      resumed = false
      onPause()
    }
  }

  override fun onAttachedToWindow() {
    super.onAttachedToWindow()
    if (windowVisibility == VISIBLE) safeResume()
  }

  override fun onDetachedFromWindow() {
    safePause()
    super.onDetachedFromWindow()
  }

  override fun onWindowVisibilityChanged(visibility: Int) {
    super.onWindowVisibilityChanged(visibility)
    if (visibility == VISIBLE) safeResume() else safePause()
  }

  fun releaseStage() {
    safePause()
  }

  fun updateCharacter(key: String?) {
    if (!key.isNullOrBlank()) stageRenderer.setCharacter(key)
  }

  fun updateBgColor(color: String?) {
    if (!color.isNullOrBlank()) stageRenderer.setBgColor(color)
  }

  fun updateReduceMotion(value: Boolean) {
    stageRenderer.setReduceMotion(value)
  }

  private fun normX(x: Float): Float = if (width > 0) (x / width) * 2f - 1f else 0f
  private fun normY(y: Float): Float = if (height > 0) (y / height) * 2f - 1f else 0f

  override fun onTouchEvent(event: MotionEvent): Boolean {
    val x = event.x
    val y = event.y
    when (event.actionMasked) {
      MotionEvent.ACTION_DOWN -> {
        downX = x
        downY = y
        downTime = event.eventTime
        horizontalDrag = false
        stageRenderer.onTouchMove(normX(x), normY(y), true)
        return true
      }
      MotionEvent.ACTION_MOVE -> {
        val dx = x - downX
        val dy = y - downY
        if (!horizontalDrag && abs(dx) > 10f && abs(dx) > abs(dy) * 1.05f) {
          horizontalDrag = true
          parent?.requestDisallowInterceptTouchEvent(true)
        }
        if (horizontalDrag) {
          stageRenderer.onTouchMove(normX(x), normY(y), true)
        }
        return true
      }
      MotionEvent.ACTION_UP -> {
        parent?.requestDisallowInterceptTouchEvent(false)
        stageRenderer.onTouchRelease()
        if (!horizontalDrag && event.eventTime - downTime < 380) {
          stageRenderer.onPetTap()
          performClick()
        }
        horizontalDrag = false
        return true
      }
      MotionEvent.ACTION_CANCEL -> {
        parent?.requestDisallowInterceptTouchEvent(false)
        stageRenderer.onTouchRelease()
        horizontalDrag = false
        return true
      }
    }
    return super.onTouchEvent(event)
  }

  override fun performClick(): Boolean {
    super.performClick()
    return true
  }
}
