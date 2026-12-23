package com.fourteen.aigirlfriend.stage

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.opengl.GLES20
import android.opengl.GLSurfaceView
import android.opengl.GLUtils
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.FloatBuffer
import java.nio.ShortBuffer
import javax.microedition.khronos.egl.EGLConfig
import javax.microedition.khronos.opengles.GL10
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * 立绘舞台 OpenGL ES 2.0 渲染器（借鉴 live2d-forge 的 rotMap 头部 3D 投影、
 * hair_inertia 固定步长弹簧惯性与法线/AO 重光照思路，移植为移动端 GLES2 网格形变运行时）。
 *
 * 单张连续高细分网格承载整身立绘：颈部做 C1 权重混合的 3D yaw/pitch/roll 旋转与透视除法，
 * 发丝权重驱动非刚性惯性摆动（发根锁定、发梢滞后回弹），配合法线/AO 重光照、动态主光方向、
 * 菲涅尔轮廓光，以及着色器内眼球注视偏移与眼睑闭合弧线（无叠层错位、无纸片平移感）。
 *
 * 所有顶点/索引缓冲一次性分配复用，onDrawFrame 零对象分配；整帧仅 2 次 draw call。
 */
class AgfStageRenderer(private val appContext: Context) : GLSurfaceView.Renderer {

  @Volatile private var pendingKey: String = "generic"
  @Volatile private var reduceMotion: Boolean = false
  @Volatile private var bgHex: Int = 0xF4EFE4
  @Volatile private var touchTargetX: Float = 0f
  @Volatile private var touchTargetY: Float = 0f
  @Volatile private var touching: Boolean = false
  @Volatile private var petImpulse: Boolean = false

  private var viewW: Int = 1
  private var viewH: Int = 1
  private var scalePx: Float = 1f
  private var unitNdc: Float = 1f

  private var bgProgram: Int = 0
  private var charProgram: Int = 0

  private var colorTex: Int = 0
  private var normalTex: Int = 0
  private var loadedKey: String = ""
  private var rig: StageRig = StageRig.of("generic")

  private val nx = 28
  private val ny = 42
  private val cols = nx + 1
  private val rows = ny + 1
  private val vertCount = cols * rows
  private val baseX = FloatArray(vertCount)
  private val baseY = FloatArray(vertCount)
  private val hairW = FloatArray(vertCount)
  private val posArray = FloatArray(vertCount * 2)
  private val posBuffer: FloatBuffer
  private val uvBuffer: FloatBuffer
  private val indexBuffer: ShortBuffer
  private val bgPosBuffer: FloatBuffer
  private val bgIndexBuffer: ShortBuffer

  // 物理状态（位置/速度成对，固定步长积分）
  private var simTime: Float = 0f
  private var accum: Float = 0f
  private var lastNanos: Long = 0L
  private var yaw: Float = 0f
  private var yawV: Float = 0f
  private var pitch: Float = 0f
  private var pitchV: Float = 0f
  private var roll: Float = 0f
  private var rollV: Float = 0f
  private var hairX: Float = 0f
  private var hairXV: Float = 0f
  private var hairY: Float = 0f
  private var hairYV: Float = 0f
  private var hemPhi: Float = 0f
  private var hemW: Float = 0f
  private var petY: Float = 0f
  private var petVY: Float = 0f
  private var blink: Float = 0f
  private var nextBlinkAt: Float = 2.4f
  private var blinkStart: Float = -10f
  private var nextSaccadeAt: Float = 1.8f
  private var gazeX: Float = 0f
  private var gazeY: Float = 0f
  private var gazeTargetX: Float = 0f
  private var gazeTargetY: Float = 0f
  private var gazeHoldUntil: Float = 0f

  init {
    posBuffer = ByteBuffer.allocateDirect(vertCount * 2 * 4).order(ByteOrder.nativeOrder()).asFloatBuffer()
    uvBuffer = ByteBuffer.allocateDirect(vertCount * 2 * 4).order(ByteOrder.nativeOrder()).asFloatBuffer()
    val indices = ShortArray(nx * ny * 6)
    var ii = 0
    for (iy in 0 until ny) {
      for (ix in 0 until nx) {
        val a = iy * cols + ix
        val b = a + 1
        val c = a + cols
        val d = c + 1
        indices[ii++] = a.toShort()
        indices[ii++] = b.toShort()
        indices[ii++] = c.toShort()
        indices[ii++] = b.toShort()
        indices[ii++] = d.toShort()
        indices[ii++] = c.toShort()
      }
    }
    indexBuffer = ByteBuffer.allocateDirect(indices.size * 2).order(ByteOrder.nativeOrder()).asShortBuffer()
    indexBuffer.put(indices)
    indexBuffer.position(0)

    val uvs = FloatArray(vertCount * 2)
    var vi = 0
    for (iy in 0 until rows) {
      val v = iy.toFloat() / ny
      for (ix in 0 until cols) {
        val u = ix.toFloat() / nx
        baseX[vi] = u * 1024f
        baseY[vi] = v * 1536f
        uvs[vi * 2] = u
        uvs[vi * 2 + 1] = v
        vi++
      }
    }
    uvBuffer.put(uvs)
    uvBuffer.position(0)

    val quad = floatArrayOf(-1f, -1f, 1f, -1f, -1f, 1f, 1f, 1f)
    bgPosBuffer = ByteBuffer.allocateDirect(quad.size * 4).order(ByteOrder.nativeOrder()).asFloatBuffer()
    bgPosBuffer.put(quad)
    bgPosBuffer.position(0)
    val qIdx = shortArrayOf(0, 1, 2, 1, 3, 2)
    bgIndexBuffer = ByteBuffer.allocateDirect(qIdx.size * 2).order(ByteOrder.nativeOrder()).asShortBuffer()
    bgIndexBuffer.put(qIdx)
    bgIndexBuffer.position(0)
  }

  fun setCharacter(key: String) {
    val mapped = if (key in setOf("shisi", "alan", "xiaoman", "generic")) key else "generic"
    if (mapped != pendingKey) pendingKey = mapped
  }

  fun setReduceMotion(v: Boolean) {
    reduceMotion = v
  }

  fun setBgColor(hex: String) {
    val clean = hex.removePrefix("#").take(6)
    val parsed = clean.toIntOrNull(16)
    if (parsed != null) bgHex = parsed
  }

  fun onTouchMove(nxNorm: Float, nyNorm: Float, isDown: Boolean) {
    touchTargetX = nxNorm.coerceIn(-1f, 1f)
    touchTargetY = nyNorm.coerceIn(-1f, 1f)
    touching = isDown
  }

  fun onTouchRelease() {
    touching = false
  }

  fun onPetTap() {
    petImpulse = true
  }

  override fun onSurfaceCreated(gl: GL10?, config: EGLConfig?) {
    bgProgram = buildProgram(BG_VS, BG_FS)
    charProgram = buildProgram(CHAR_VS, CHAR_FS)
    lastNanos = 0L
    if (loadedKey.isNotEmpty()) {
      pendingKey = loadedKey
      loadTexturesFor(loadedKey)
    } else {
      loadTexturesFor(pendingKey)
    }
  }

  override fun onSurfaceChanged(gl: GL10?, width: Int, height: Int) {
    viewW = max(1, width)
    viewH = max(1, height)
    GLES20.glViewport(0, 0, viewW, viewH)
    scalePx = min(viewW / 1024f, viewH / 1536f) * 0.88f
    unitNdc = scalePx / (viewH / 2f)
  }

  override fun onDrawFrame(gl: GL10?) {
    if (pendingKey != loadedKey || colorTex == 0) {
      loadTexturesFor(pendingKey)
    }
    val now = System.nanoTime()
    val dt = if (lastNanos == 0L) 1f / 60f else ((now - lastNanos) / 1_000_000_000.0).toFloat().coerceIn(0f, 0.05f)
    lastNanos = now

    if (petImpulse) {
      petImpulse = false
      if (!reduceMotion) {
        petVY = -520f
        hairXV += if (yaw >= 0f) -120f else 120f
        blinkStart = simTime
        nextBlinkAt = simTime + 1.6f
      }
    }

    if (!reduceMotion) {
      accum += dt
      val h = 1f / 120f
      var steps = 0
      while (accum >= h && steps < 8) {
        stepPhysics(h)
        accum -= h
        steps++
      }
      if (steps == 8) accum = 0f
    } else {
      yaw = 0f; pitch = 0f; roll = 0f; hairX = 0f; hairY = 0f; hemPhi = 0f
      petY = 0f; blink = 0f; gazeX = 0f; gazeY = 0f
      simTime += dt
    }

    buildVertices()

    val r = ((bgHex shr 16) and 0xFF) / 255f
    val g = ((bgHex shr 8) and 0xFF) / 255f
    val b = (bgHex and 0xFF) / 255f
    GLES20.glClearColor(r, g, b, 1f)
    GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT)
    GLES20.glDisable(GLES20.GL_DEPTH_TEST)
    GLES20.glDisable(GLES20.GL_BLEND)

    drawBackground()
    drawCharacter()
  }

  private fun springStep(x: Float, v: Float, target: Float, k: Float, c: Float, h: Float, drive: Float = 0f): FloatArray {
    // 返回值仅在这里由调用点拆箱？不——避免分配，改用预分配 scratch
    scratch[0] = v + (-k * (x - target) - c * v + drive) * h
    scratch[1] = x + scratch[0] * h
    return scratch
  }

  private val scratch = FloatArray(2)

  private fun stepPhysics(h: Float) {
    simTime += h
    val tx: Float
    val ty: Float
    if (touching) {
      tx = touchTargetX * 24f
      ty = touchTargetY * 13f
      gazeTargetX = touchTargetX * 0.95f
      gazeTargetY = touchTargetY * 0.85f
      gazeHoldUntil = simTime + 0.8f
    } else {
      tx = sin(simTime * 0.47f) * 6.5f + sin(simTime * 0.19f) * 4.0f
      ty = sin(simTime * 0.83f) * 2.4f
      if (simTime >= nextSaccadeAt) {
        gazeTargetX = ((Math.random() * 2.0 - 1.0) * 0.62).toFloat()
        gazeTargetY = ((Math.random() * 2.0 - 1.0) * 0.30).toFloat()
        gazeHoldUntil = simTime + 0.55f + (Math.random() * 0.9).toFloat()
        nextSaccadeAt = simTime + 2.2f + (Math.random() * 2.6).toFloat()
      }
      if (simTime > gazeHoldUntil) {
        gazeTargetX *= 0.985f
        gazeTargetY *= 0.985f
      }
    }

    // 头部 yaw / pitch / roll 弹簧（k/c 对应欠阻尼柔性颈部）
    springStep(yaw, yawV, tx, 58f, 10.5f, h)
    yawV = scratch[0]; yaw = scratch[1]
    springStep(pitch, pitchV, ty, 68f, 11f, h)
    pitchV = scratch[0]; pitch = scratch[1]
    val rollTarget = -tx * 0.14f + sin(simTime * 0.61f) * 1.6f + (if (petY < -1f) -petY * 0.12f else 0f)
    springStep(roll, rollV, rollTarget, 52f, 10f, h)
    rollV = scratch[0]; roll = scratch[1]

    // 发丝惯性摆动（由头部角速度与风力驱动，低阻尼二阶弹簧）
    val wind = sin(simTime * 1.35f) * 0.9f + sin(simTime * 2.3f) * 0.4f
    val hairDriveX = -yawV * 2.6f + wind * 5.5f
    springStep(hairX, hairXV, wind * 1.4f, 88f, 5.8f, h, hairDriveX)
    hairXV = scratch[0]; hairX = scratch[1]
    springStep(hairY, hairYV, 0f, 110f, 6.5f, h, -yawV * 0.9f)
    hairYV = scratch[0]; hairY = scratch[1]

    // 裙摆/衣摆二阶弹簧（参考 live2d-forge hemW 方程 k=58, c≈4.2）
    hemW += (-58f * hemPhi - 4.2f * hemW - yawV * 0.22f) * h
    hemPhi += hemW * h

    // 摸头跳跃回弹
    petVY += (-240f * petY - 13f * petVY) * h
    petY += petVY * h

    // 眼球快速弹簧（saccade 先于头部）
    gazeX += (gazeTargetX - gazeX) * min(1f, h * 22f)
    gazeY += (gazeTargetY - gazeY) * min(1f, h * 22f)

    // 眨眼包络：快闭慢开 230ms
    if (simTime >= nextBlinkAt) {
      blinkStart = simTime
      nextBlinkAt = simTime + 2.3f + (Math.random() * 3.0).toFloat()
    }
    val bp = (simTime - blinkStart) / 0.23f
    blink = when {
      bp < 0f || bp >= 1f -> 0f
      bp < 0.38f -> smooth01(bp / 0.38f)
      else -> 1f - smooth01((bp - 0.38f) / 0.62f)
    }
  }

  private fun smooth01(t: Float): Float {
    val c = t.coerceIn(0f, 1f)
    return c * c * (3f - 2f * c)
  }

  private fun buildVertices() {
    val yawR = yaw * (Math.PI.toFloat() / 180f)
    val pitchR = pitch * (Math.PI.toFloat() / 180f)
    val rollR = roll * (Math.PI.toFloat() / 180f)
    val cosY = cos(yawR); val sinY = sin(yawR)
    val cosP = cos(pitchR); val sinP = sin(pitchR)
    val cosR = cos(rollR); val sinR = sin(rollR)
    val neckX = rig.neckX
    val neckY = rig.neckY
    val footY = rig.footY
    val breath = if (reduceMotion) 0.5f else 0.5f + 0.5f * sin(simTime * 1.65f)
    val breathAmp = (breath - 0.5f) * 2f
    val hxTrans = sinY * 18f
    val footSpan = max(1f, footY - neckY)

    for (i in 0 until vertCount) {
      val x0 = baseX[i]
      val y0 = baseY[i]

      // 身体：呼吸胸腔扩张 + 脚踝支点重心微摆 + 衣摆惯性
      val chestBand = exp(-(((y0 - 560f) / 230f).pow(2f)))
      val aboveFoot = ((footY - y0) / footSpan).coerceIn(0f, 1f)
      val bodyX = x0 + (x0 - 512f) * 0.012f * breathAmp * chestBand +
        (hairX * 0.12f + yaw * 0.55f) * aboveFoot * aboveFoot +
        hemPhi * 3.2f * smooth01((y0 - 640f) / 180f)
      val bodyY = y0 - 3.2f * breathAmp * aboveFoot + petY * 0.85f

      // 头部：live2d-forge rotMap 思路（球面深度 z + yaw 旋转 + pitch + 透视除法 + roll 歪头）
      val dx = x0 - neckX
      val dy = y0 - neckY
      val zNorm = (dx / 138f).coerceIn(-1f, 1f)
      val z0 = sqrt(max(0f, 1f - zNorm * zNorm)) * 62f
      val x1 = dx * cosY + z0 * sinY
      val z1 = -dx * sinY + z0 * cosY
      val y1 = dy * cosP - z1 * sinP
      val persp = 1250f / max(600f, 1250f - z1)
      val xr = x1 * cosR - y1 * sinR
      val yr = x1 * sinR + y1 * cosR
      val headX = neckX + xr * persp + hxTrans
      val headY = neckY + yr * persp + petY

      // 颈部 C1 权重混合（neckY+60 以下为纯身体，neckY-10 以上为纯头部）
      val wH = smooth01((neckY + 60f - y0) / 70f)
      var px = bodyX + (headX - bodyX) * wH
      val py = bodyY + (headY - bodyY) * wH

      // 发丝非刚性自由摆动（发根权重≈0，发梢权重最大，相位随横向位置微错开）
      val hw = hairW[i]
      if (hw > 0.003f) {
        val phase = sin(simTime * 2.7f + x0 * 0.022f) * 1.8f
        px += (hairX + phase) * hw
      }

      posArray[i * 2] = px
      posArray[i * 2 + 1] = py
    }
    posBuffer.clear()
    posBuffer.put(posArray)
    posBuffer.position(0)
  }

  private fun drawBackground() {
    GLES20.glUseProgram(bgProgram)
    val aPos = GLES20.glGetAttribLocation(bgProgram, "aPos")
    GLES20.glEnableVertexAttribArray(aPos)
    GLES20.glVertexAttribPointer(aPos, 2, GLES20.GL_FLOAT, false, 0, bgPosBuffer)
    GLES20.glUniform3f(GLES20.glGetUniformLocation(bgProgram, "uBg"), ((bgHex shr 16) and 0xFF) / 255f, ((bgHex shr 8) and 0xFF) / 255f, (bgHex and 0xFF) / 255f)
    GLES20.glUniform1f(GLES20.glGetUniformLocation(bgProgram, "uAspect"), viewW.toFloat() / viewH)
    GLES20.glUniform1f(GLES20.glGetUniformLocation(bgProgram, "uPx"), 2f / viewH)
    val gcY = (560f - 768f) * (-unitNdc) + 0.10f
    val ringScale = min(1f, (viewW.toFloat() / viewH) / 0.64f)
    GLES20.glUniform1f(GLES20.glGetUniformLocation(bgProgram, "uGcY"), gcY)
    GLES20.glUniform1f(GLES20.glGetUniformLocation(bgProgram, "uRingScale"), ringScale)
    val footNdcY = (1472f - 768f) * (-unitNdc) + 0.10f + petY * (-unitNdc)
    GLES20.glUniform1f(GLES20.glGetUniformLocation(bgProgram, "uFootY"), footNdcY)
    val shScale = (1f - (petY / -160f).coerceIn(-0.25f, 0.3f)).coerceIn(0.75f, 1.2f)
    GLES20.glUniform1f(GLES20.glGetUniformLocation(bgProgram, "uShadowScale"), shScale)
    GLES20.glDrawElements(GLES20.GL_TRIANGLES, 6, GLES20.GL_UNSIGNED_SHORT, bgIndexBuffer)

    GLES20.glEnable(GLES20.GL_BLEND)
    GLES20.glBlendFunc(GLES20.GL_ONE, GLES20.GL_ONE_MINUS_SRC_ALPHA)
  }

  private fun drawCharacter() {
    GLES20.glUseProgram(charProgram)

    GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
    GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, colorTex)
    GLES20.glUniform1i(GLES20.glGetUniformLocation(charProgram, "uColor"), 0)
    GLES20.glActiveTexture(GLES20.GL_TEXTURE1)
    GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, normalTex)
    GLES20.glUniform1i(GLES20.glGetUniformLocation(charProgram, "uNormalAo"), 1)

    GLES20.glUniform2f(GLES20.glGetUniformLocation(charProgram, "uScale"), scalePx / (viewW / 2f), -scalePx / (viewH / 2f))
    GLES20.glUniform4f(GLES20.glGetUniformLocation(charProgram, "uEyeL"), rig.eyeLU, rig.eyeLV, rig.eyeHalfWU, rig.eyeHalfHV)
    GLES20.glUniform4f(GLES20.glGetUniformLocation(charProgram, "uEyeR"), rig.eyeRU, rig.eyeRV, rig.eyeHalfWU, rig.eyeHalfHV)
    GLES20.glUniform1f(GLES20.glGetUniformLocation(charProgram, "uBlink"), blink)
    GLES20.glUniform2f(GLES20.glGetUniformLocation(charProgram, "uGaze"), gazeX, gazeY)

    // 动态主光方向：随头部转向与触摸位置移动（拖动时高光在发丝与脸颊上流动）
    val lx = -0.40f + yaw * 0.016f + (if (touching) touchTargetX * 0.35f else 0f)
    val ly = -0.55f + (if (touching) touchTargetY * 0.30f else 0f) + pitch * 0.008f
    GLES20.glUniform3f(GLES20.glGetUniformLocation(charProgram, "uLight"), lx, ly, 0.74f)

    val aPos = GLES20.glGetAttribLocation(charProgram, "aPos")
    val aUv = GLES20.glGetAttribLocation(charProgram, "aUv")
    GLES20.glEnableVertexAttribArray(aPos)
    GLES20.glEnableVertexAttribArray(aUv)
    GLES20.glVertexAttribPointer(aPos, 2, GLES20.GL_FLOAT, false, 0, posBuffer)
    GLES20.glVertexAttribPointer(aUv, 2, GLES20.GL_FLOAT, false, 0, uvBuffer)
    GLES20.glDrawElements(GLES20.GL_TRIANGLES, nx * ny * 6, GLES20.GL_UNSIGNED_SHORT, indexBuffer)
    GLES20.glDisableVertexAttribArray(aPos)
    GLES20.glDisableVertexAttribArray(aUv)
  }

  private fun loadTexturesFor(key: String) {
    if (colorTex != 0) {
      val ids = intArrayOf(colorTex, normalTex)
      GLES20.glDeleteTextures(2, ids, 0)
      colorTex = 0
      normalTex = 0
    }
    rig = StageRig.of(key)
    colorTex = loadTexture("stage/$key/color.png")
    normalTex = loadTexture("stage/$key/normal_ao.png")

    // 采样发丝权重到网格顶点（仅建网一次，采样后回收位图）
    val opts = BitmapFactory.Options().apply { inScaled = false; inPremultiplied = false }
    val hwBmp: Bitmap = appContext.assets.open("stage/$key/hair_weight.png").use {
      BitmapFactory.decodeStream(it, null, opts)
    } ?: throw IllegalStateException("Decode failed: hair_weight $key")
    val hwW = hwBmp.width
    val hwH = hwBmp.height
    val pixels = IntArray(hwW * hwH)
    hwBmp.getPixels(pixels, 0, hwW, 0, 0, hwW, hwH)
    hwBmp.recycle()
    for (i in 0 until vertCount) {
      val px = ((baseX[i] / 1024f) * (hwW - 1)).toInt().coerceIn(0, hwW - 1)
      val py = ((baseY[i] / 1536f) * (hwH - 1)).toInt().coerceIn(0, hwH - 1)
      val red = pixels[py * hwW + px] and 0xFF
      hairW[i] = red / 255f
    }
    loadedKey = key
  }

  private fun loadTexture(path: String): Int {
    val opts = BitmapFactory.Options().apply { inScaled = false; inPremultiplied = false }
    val bmp: Bitmap = appContext.assets.open(path).use {
      BitmapFactory.decodeStream(it, null, opts)
    } ?: throw IllegalStateException("Decode failed: $path")
    val ids = IntArray(1)
    GLES20.glGenTextures(1, ids, 0)
    val tex = ids[0]
    GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, tex)
    GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_LINEAR)
    GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MAG_FILTER, GLES20.GL_LINEAR)
    GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_S, GLES20.GL_CLAMP_TO_EDGE)
    GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_T, GLES20.GL_CLAMP_TO_EDGE)
    GLUtils.texImage2D(GLES20.GL_TEXTURE_2D, 0, bmp, 0)
    bmp.recycle()
    GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, 0)
    return tex
  }

  private fun buildProgram(vsSrc: String, fsSrc: String): Int {
    val vs = compileShader(GLES20.GL_VERTEX_SHADER, vsSrc)
    val fs = compileShader(GLES20.GL_FRAGMENT_SHADER, fsSrc)
    val prog = GLES20.glCreateProgram()
    GLES20.glAttachShader(prog, vs)
    GLES20.glAttachShader(prog, fs)
    GLES20.glLinkProgram(prog)
    val link = IntArray(1)
    GLES20.glGetProgramiv(prog, GLES20.GL_LINK_STATUS, link, 0)
    if (link[0] == 0) {
      val msg = GLES20.glGetProgramInfoLog(prog)
      GLES20.glDeleteProgram(prog)
      throw IllegalStateException("Stage program link failed: $msg")
    }
    GLES20.glDeleteShader(vs)
    GLES20.glDeleteShader(fs)
    return prog
  }

  private fun compileShader(type: Int, src: String): Int {
    val sh = GLES20.glCreateShader(type)
    GLES20.glShaderSource(sh, src)
    GLES20.glCompileShader(sh)
    val ok = IntArray(1)
    GLES20.glGetShaderiv(sh, GLES20.GL_COMPILE_STATUS, ok, 0)
    if (ok[0] == 0) {
      val msg = GLES20.glGetShaderInfoLog(sh)
      GLES20.glDeleteShader(sh)
      throw IllegalStateException("Stage shader compile failed: $msg")
    }
    return sh
  }

  companion object {
    private const val BG_VS = """
      attribute vec2 aPos;
      varying vec2 vNdc;
      void main() {
        vNdc = aPos;
        gl_Position = vec4(aPos, 0.0, 1.0);
      }
    """

    private const val BG_FS = """
      precision mediump float;
      varying vec2 vNdc;
      uniform vec3 uBg;
      uniform float uAspect;
      uniform float uPx;
      uniform float uGcY;
      uniform float uRingScale;
      uniform float uFootY;
      uniform float uShadowScale;

      float ringLine(float r, float target, float halfW) {
        return 1.0 - smoothstep(halfW * 0.45, halfW * 1.6, abs(r - target));
      }

      void main() {
        vec2 p = vec2(vNdc.x * uAspect, vNdc.y);
        vec2 gc = vec2(0.0, uGcY);
        float r = length(p - gc);

        // 实色浅纸底 + 柔白中心光晕（绝不出现深色背景）
        float glow = exp(-r * r * 2.6);
        vec3 col = mix(uBg, vec3(1.0, 0.996, 0.982), glow * 0.82);
        float grain = fract(sin(dot(gl_FragCoord.xy, vec2(12.9898, 78.233))) * 43758.5453) - 0.5;
        col += grain * 0.007;

        // 脚下浅暖色椭圆接触阴影
        float dx = vNdc.x / (0.20 * uShadowScale);
        float dy = (vNdc.y - uFootY) / (0.030 * uShadowScale);
        float d2 = dx * dx + dy * dy;
        float shadow = exp(-d2 * 1.6) * 0.24;
        col = mix(col, vec3(0.80, 0.77, 0.72), shadow);

        float hw = uPx * 1.05;
        // 浅雾蓝同心细环与刻度（全部是浅色粉彩块面）
        float r1 = ringLine(r, 0.30 * uRingScale, hw);
        float r2 = ringLine(r, 0.43 * uRingScale, hw);
        float r3 = ringLine(r, 0.55 * uRingScale, hw * 1.1);
        col = mix(col, vec3(0.71, 0.80, 0.85), clamp(r1 * 0.50 + r2 * 0.44 + r3 * 0.62, 0.0, 0.7));

        float ang = atan(p.y - gc.y, p.x - gc.x);
        float seg = fract(ang / 6.2831853 * 60.0 + 0.5) - 0.5;
        float segW = (uPx / max(0.1, 0.55 * uRingScale)) * 1.25 / 0.10472;
        float angMask = 1.0 - smoothstep(segW * 0.4, segW, abs(seg));
        float radMask = step(0.525 * uRingScale, r) * (1.0 - step(0.55 * uRingScale, r));
        col = mix(col, vec3(0.65, 0.77, 0.84), angMask * radMask * 0.55);

        // 地面透视双椭圆浅轨道
        float e1 = length(vec2(vNdc.x / 0.42, (vNdc.y - uFootY) / 0.048));
        float e2 = length(vec2(vNdc.x / 0.54, (vNdc.y - uFootY) / 0.064));
        float er1 = 1.0 - smoothstep(0.018, 0.045, abs(e1 - 1.0));
        float er2 = 1.0 - smoothstep(0.015, 0.04, abs(e2 - 1.0));
        col = mix(col, vec3(0.72, 0.81, 0.86), clamp(er1 * 0.52 + er2 * 0.30, 0.0, 0.65));

        gl_FragColor = vec4(col, 1.0);
      }
    """

    private const val CHAR_VS = """
      attribute vec2 aPos;
      attribute vec2 aUv;
      uniform vec2 uScale;
      varying vec2 vUv;
      void main() {
        vUv = aUv;
        gl_Position = vec4((aPos.x - 512.0) * uScale.x, (aPos.y - 768.0) * uScale.y + 0.10, 0.0, 1.0);
      }
    """

    private const val CHAR_FS = """
      precision mediump float;
      varying vec2 vUv;
      uniform sampler2D uColor;
      uniform sampler2D uNormalAo;
      uniform vec4 uEyeL;
      uniform vec4 uEyeR;
      uniform float uBlink;
      uniform vec2 uGaze;
      uniform vec3 uLight;

      vec4 shadeEye(vec4 tex, vec2 uv, vec4 eye) {
        vec2 d = (uv - eye.xy) / eye.zw;
        float r2 = dot(d, d);
        if (r2 < 2.1) {
          // 视线跟随：眼球区域 UV 平滑偏移（眼睑边缘平滑回落，不外溢到眼白外）
          float w = (1.0 - smoothstep(0.30, 1.12, r2)) * (1.0 - uBlink);
          vec2 shift = uGaze * vec2(eye.z * 0.19, eye.w * 0.15) * w;
          tex = texture2D(uColor, uv - shift);

          if (uBlink > 0.002) {
            // 上眼睑自上而下扫过，闭合后停在自然下睑弧位置
            float lidSweep = mix(-1.32, 1.36, uBlink);
            float restArc = mix(-1.25, 0.22, uBlink) + 0.16 * d.x * d.x;
            float lidLine = mix(lidSweep, restArc, smoothstep(0.72, 1.0, uBlink)) + 0.08 * d.x * d.x;
            float eyeRegion = (1.0 - smoothstep(0.85, 1.22, r2)) * step(abs(d.x), 1.18);
            float cover = (1.0 - smoothstep(lidLine - 0.06, lidLine + 0.06, d.y)) * eyeRegion;
            vec3 skin = texture2D(uColor, vec2(eye.x + (uv.x - eye.x) * 0.55, eye.y + eye.w * 1.62)).rgb;
            tex.rgb = mix(tex.rgb, skin, cover * 0.98);
            float lashW = 0.045 + 0.025 * uBlink;
            float lash = (1.0 - smoothstep(lashW * 0.45, lashW, abs(d.y - lidLine))) *
                         (1.0 - smoothstep(0.96, 1.14, abs(d.x)));
            tex.rgb = mix(tex.rgb, vec3(0.24, 0.18, 0.15), lash * uBlink * 0.88);
          }
        }
        return tex;
      }

      void main() {
        vec4 base = texture2D(uColor, vUv);
        if (base.a < 0.01) discard;
        vec4 tex = shadeEye(base, vUv, uEyeL);
        tex = shadeEye(tex, vUv, uEyeR);

        vec4 na = texture2D(uNormalAo, vUv);
        vec3 N = normalize(na.xyz * 2.0 - 1.0 + vec3(0.0, 0.0, 0.18));
        float ao = mix(1.0, na.w, 0.65);
        vec3 L = normalize(uLight);
        float nl = dot(N, L);
        float wrap = clamp((nl + 0.55) / 1.55, 0.0, 1.0);
        float hemi = clamp(-N.y * 0.5 + 0.5, 0.0, 1.0);
        float ambGain = mix(0.42, 0.54, hemi);
        float keyGain = 0.62 * wrap;
        float total = max(0.66, (ambGain + keyGain) * mix(1.0, ao, 0.65));

        vec3 warmKey = mix(vec3(1.0), vec3(1.045, 1.005, 0.955), wrap);
        vec3 lit = tex.rgb * total * warmKey;

        // 柔和发丝/织物丝光与菲涅尔暖白轮廓光
        vec3 H = normalize(L + vec3(0.0, 0.0, 1.0));
        float spec = pow(max(dot(N, H), 0.0), 26.0) * 0.055;
        float fres = pow(1.0 - clamp(N.z, 0.0, 1.0), 3.0);
        float rimAlign = smoothstep(-0.1, 0.75, dot(N.xy, normalize(vec2(0.68, -0.74))));
        lit += vec3(1.0, 0.975, 0.92) * (spec + fres * rimAlign * 0.14);

        lit = min(lit, vec3(1.0));
        gl_FragColor = vec4(lit * base.a, base.a);
      }
    """
  }
}
