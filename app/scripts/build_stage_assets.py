"""
世界页立绘舞台离线表面烘焙（参考 live2d-forge `pack --bake-surface` 路线）。

输入：`app/assets/stage_src/<key>.png`（全身透明立绘，归一化到 1024×1536）。
输出：`app/android/app/src/main/assets/stage/<key>/`
  - color.png      归一化 RGBA 立绘
  - normal_ao.png  RGB=轮廓膨胀+头部椭球混合法线 (0..1)，A=烘焙 AO（255=无遮挡）
  - hair_weight.png R=发丝自由权重（CPU 建网时采样，不进 GPU 纹理）

另在 C:/Temp/stage_clay_preview.jpg 输出多光源方向的黏土光照预览，供离线核对法线朝向。
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "assets" / "stage_src"
OUT_ROOT = ROOT / "android" / "app" / "src" / "main" / "assets" / "stage"
W, H = 1024, 1536

# 逐角色标定（画布像素坐标）：双眼中心/半宽半高、颈部支点、头部椭球与内脸椭圆
RIG = {
    "shisi": {
        "eye_l": (469, 222), "eye_r": (556, 211), "eye_hw": 25, "eye_hh": 29,
        "neck": (510, 332), "head_c": (508, 192), "head_r": (128, 138),
        "face_c": (510, 208), "face_r": (84, 96),
    },
    "alan": {
        "eye_l": (453, 222), "eye_r": (537, 217), "eye_hw": 25, "eye_hh": 28,
        "neck": (495, 334), "head_c": (496, 196), "head_r": (124, 128),
        "face_c": (496, 214), "face_r": (80, 90),
    },
    "xiaoman": {
        "eye_l": (468, 216), "eye_r": (549, 209), "eye_hw": 24, "eye_hh": 27,
        "neck": (509, 328), "head_c": (508, 190), "head_r": (124, 130),
        "face_c": (509, 206), "face_r": (80, 92),
    },
    "generic": {
        "eye_l": (462, 216), "eye_r": (556, 210), "eye_hw": 25, "eye_hh": 27,
        "neck": (508, 334), "head_c": (508, 192), "head_r": (128, 134),
        "face_c": (508, 208), "face_r": (82, 92),
    },
}


def blur_gray(arr: np.ndarray, radius: float) -> np.ndarray:
    im = Image.fromarray(np.clip(arr * 255.0, 0, 255).astype(np.uint8), mode="L")
    return np.asarray(im.filter(ImageFilter.GaussianBlur(radius)), dtype=np.float32) / 255.0


def build_one(key: str) -> None:
    cfg = RIG[key]
    raw = Image.open(SRC_DIR / f"{key}.png").convert("RGBA")
    a = np.asarray(raw.getchannel("A"))
    ys, xs = np.where(a > 24)
    raw = raw.crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))
    th = 1400
    tw = int(round(raw.width * th / raw.height))
    raw = raw.resize((tw, th), Image.LANCZOS)
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    canvas.paste(raw, (W // 2 - tw // 2, 1472 - th), raw)
    rgba = np.asarray(canvas).astype(np.float32)
    rgba[:, :, 3] = np.where(rgba[:, :, 3] < 20, 0, rgba[:, :, 3])
    out_dir = OUT_ROOT / key
    out_dir.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rgba.astype(np.uint8), "RGBA").save(out_dir / "color.png", optimize=True)

    alpha = rgba[:, :, 3] / 255.0
    solid = (alpha > 0.5).astype(np.float32)

    # 1) 多尺度轮廓膨胀高度场（形成贯穿上衣/头发的圆润体积，而非仅边缘一圈） + 头部椭球高度
    h_sil = 0.55 * blur_gray(solid, 26.0) + 0.45 * blur_gray(solid, 64.0)
    gy_s, gx_s = np.gradient(h_sil)

    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    hcx, hcy = cfg["head_c"]
    hrx, hry = cfg["head_r"]
    ex = (xx - hcx) / hrx
    ey = (yy - hcy) / hry
    ell = np.clip(1.0 - ex * ex - ey * ey, 0.0, 1.0)
    hz = (ell ** 2) * 0.85
    hz_s = hz
    gy_h, gx_h = np.gradient(hz_s)

    # 细微布料/发丝纹理起伏（亮度高频）
    lum = (rgba[:, :, 0] * 0.299 + rgba[:, :, 1] * 0.587 + rgba[:, :, 2] * 0.114) / 255.0
    detail = (lum - blur_gray(lum, 5.0)) * solid

    nx = np.clip(-gx_s * 30.0 - gx_h * 34.0 + detail * 0.18, -0.55, 0.55)
    ny = np.clip(-gy_s * 30.0 - gy_h * 34.0 + detail * 0.18, -0.55, 0.55)
    nz = np.ones_like(nx) * 1.0
    norm = np.sqrt(nx * nx + ny * ny + nz * nz)
    nx, ny, nz = nx / norm, ny / norm, nz / norm

    # 2) AO：内外模糊差柔和遮蔽（克制，避免脏暗）
    b_small = blur_gray(solid, 4.0)
    b_large = blur_gray(solid, 22.0)
    occ = np.clip((b_large - b_small) * 3.2, 0.0, 1.0)
    ao = (1.0 - 0.20 * occ).astype(np.float32)

    normal_ao = np.zeros((H, W, 4), dtype=np.uint8)
    normal_ao[:, :, 0] = np.clip((nx * 0.5 + 0.5) * 255.0, 0, 255).astype(np.uint8)
    normal_ao[:, :, 1] = np.clip((ny * 0.5 + 0.5) * 255.0, 0, 255).astype(np.uint8)
    normal_ao[:, :, 2] = np.clip((nz * 0.5 + 0.5) * 255.0, 0, 255).astype(np.uint8)
    normal_ao[:, :, 3] = np.clip(ao * 255.0, 0, 255).astype(np.uint8)
    Image.fromarray(normal_ao, "RGBA").save(out_dir / "normal_ao.png", optimize=True)

    # 3) 发丝自由权重：头外轮廓内、内脸椭圆外，随离发根距离增大，软模糊防折痕
    fcx, fcy = cfg["face_c"]
    frx, fry = cfg["face_r"]
    face_d = ((xx - fcx) / frx) ** 2 + ((yy - fcy) / fry) ** 2
    neck_y = cfg["neck"][1]
    region = (yy < neck_y + 270) & (yy > 30) & (face_d > 1.05)
    length_w = np.clip((yy - 115.0) / 280.0, 0.16, 1.0)
    hw = np.where(region, length_w, 0.0) * solid
    hw = blur_gray(hw, 14.0) * solid
    hw_img = np.zeros((H, W, 4), dtype=np.uint8)
    hw_img[:, :, 0] = np.clip(hw * 255.0, 0, 255).astype(np.uint8)
    hw_img[:, :, 1] = hw_img[:, :, 0]
    hw_img[:, :, 2] = hw_img[:, :, 0]
    hw_img[:, :, 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    Image.fromarray(hw_img, "RGBA").save(out_dir / "hair_weight.png", optimize=True)

    # 4) 黏土光照预览（左上主光 + 柔和半球环境，验证 ny/nx 方向）
    light_dir = np.array([-0.42, -0.56, 0.72], dtype=np.float32)
    light_dir /= np.linalg.norm(light_dir)
    ndl = np.clip(nx * light_dir[0] + ny * light_dir[1] + nz * light_dir[2], 0.0, 1.0)
    hemi = np.clip(-ny * 0.5 + 0.5, 0.0, 1.0)
    clay = (0.30 + 0.68 * ndl + 0.06 * hemi) * ao
    clay_rgb = np.stack([clay * 0.94, clay * 0.90, clay * 0.85], axis=-1)
    clay_rgb = np.where(alpha[:, :, None] > 0.01, clay_rgb, 0.97)
    return clay_rgb


def main() -> None:
    panels = []
    for key in ["shisi", "alan", "xiaoman", "generic"]:
        panels.append(build_one(key))
        print("built", key)
    thumbs = [Image.fromarray(np.clip(p * 255, 0, 255).astype(np.uint8)).resize((256, 384), Image.LANCZOS) for p in panels]
    sheet = Image.new("RGB", (256 * 4, 384), (250, 247, 241))
    for i, t in enumerate(thumbs):
        sheet.paste(t, (i * 256, 0))
    sheet.save(r"C:\Temp\stage_clay_preview.jpg", quality=92)


if __name__ == "__main__":
    main()
