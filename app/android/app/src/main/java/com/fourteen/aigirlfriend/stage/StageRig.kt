package com.fourteen.aigirlfriend.stage

/**
 * 世界舞台单角色骨骼/五官标定参数（与 app/scripts/build_stage_assets.py 的 RIG 一一对应）。
 * UV 坐标基于 1024×1536 画布，v=0 为图像顶部。
 */
data class StageRig(
  val key: String,
  val eyeLU: Float,
  val eyeLV: Float,
  val eyeRU: Float,
  val eyeRV: Float,
  val eyeHalfWU: Float,
  val eyeHalfHV: Float,
  val neckX: Float,
  val neckY: Float,
  val footY: Float = 1472f,
) {
  companion object {
    private const val W = 1024f
    private const val H = 1536f

    fun of(rawKey: String): StageRig {
      val key = when (rawKey) {
        "shisi", "alan", "xiaoman", "generic" -> rawKey
        else -> "generic"
      }
      return when (key) {
        "shisi" -> make(key, 469, 222, 556, 211, 25, 29, 510, 332)
        "alan" -> make(key, 453, 222, 537, 217, 25, 28, 495, 334)
        "xiaoman" -> make(key, 468, 216, 549, 209, 24, 27, 509, 328)
        else -> make(key, 462, 216, 556, 210, 25, 27, 508, 334)
      }
    }

    private fun make(
      key: String,
      exL: Int, eyL: Int, exR: Int, eyR: Int, hw: Int, hh: Int,
      neckX: Int, neckY: Int,
    ): StageRig = StageRig(
      key = key,
      eyeLU = exL / W,
      eyeLV = eyL / H,
      eyeRU = exR / W,
      eyeRV = eyR / H,
      eyeHalfWU = hw / W,
      eyeHalfHV = hh / H,
      neckX = neckX.toFloat(),
      neckY = neckY.toFloat(),
    )
  }
}
