"""
桌宠 / 世界页 Live2D-like 分层资产生成器（可重复执行）。

输入：`app/assets/pets/<char>/<state>.png`（512×640 RGBA 单张立绘）。
输出：
  - `app/assets/pets/layers/<char>/<state>/<layer>.png` 全画布透明对齐层；
  - 每角色 rig 覆盖层 `eyes_closed.png` / `mouth_open.png`（跨状态复用）；
  - 共享伪光照 `layers/_lighting/ao.png` / `highlight.png` / `hair_flow.png`；
  - `layers/layer_ir.json`：z-order、anchor、遮挡、视差 / 弹簧参数、眨眼 / 呼吸 / 视线 / 表情状态映射。

分层原则：保留原图像素，不重绘；每个非透明像素恰好归入一层，按 z-order 重组合
与原图外观一致。眼睛 / 嘴 / 前发在人脸椭圆内精确分离；人脸内其余歧义像素落到
body 不影响重组（body 绘于 face 之下，同位置仍可见）。

用法：
  python app/scripts/build_live2d_layers.py            # 生成到 repo assets
  python app/scripts/build_live2d_layers.py --copy-to C:\\agfb\\app\\assets
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
from dataclasses import dataclass, field

from PIL import Image, ImageDraw

CANVAS_W = 512
CANVAS_H = 640

CHARS = ["shisi", "alan", "xiaoman", "generic"]
STATES = ["idle", "happy", "sleep", "read", "listen"]

# 运行时层序（自底向上）。
LAYER_ORDER = [
    "back_hair",
    "body",
    "face",
    "eyes_open",
    "eyes_closed",
    "mouth",
    "mouth_open",
    "front_hair",
    "ornament",
]

# 每状态从原图切出的层；rig 覆盖层跨状态复用。
STATE_LAYERS = ["back_hair", "body", "face", "eyes_open", "mouth", "front_hair", "ornament"]


@dataclass
class Ellipse:
    cx: float
    cy: float
    rx: float
    ry: float

    def contains(self, x: float, y: float) -> bool:
        if self.rx <= 0 or self.ry <= 0:
            return False
        return ((x - self.cx) / self.rx) ** 2 + ((y - self.cy) / self.ry) ** 2 <= 1.0


@dataclass
class CharRig:
    face: Ellipse
    eyes: list[Ellipse]
    mouth: Ellipse
    # 饰物颜色判定（RGB 区间）；空列表表示该角色不抽饰物层。
    ornament_ranges: list[tuple[int, int, int, int, int, int]] = field(default_factory=list)


# ── 颜色判定（chibi 立绘）──────────────────────────────────

def is_skin(r: int, g: int, b: int, a: int) -> bool:
    if a < 128:
        return False
    # 暖奶油 / 桃色皮肤：R>=G>=B，色差不大，亮度偏高。
    return (
        r > 190
        and g > 150
        and b > 125
        and r >= g
        and g >= b - 14
        and (r - b) < 95
    )


def is_hair(r: int, g: int, b: int, a: int) -> bool:
    if a < 128:
        return False
    # 深棕 / 近黑发：整体偏暗，R 略大于 G、B。
    return r < 128 and g < 108 and b < 98 and r >= g - 12


def in_ornament(r: int, g: int, b: int, ranges: list[tuple[int, int, int, int, int, int]]) -> bool:
    return any(r0 <= r <= r1 and g0 <= g <= g1 and b0 <= b <= b1 for r0, r1, g0, g1, b0, b1 in ranges)


# ── 各角色锚点（基于 idle 立绘测量；512×640 画布）─────────────

RIGS: dict[str, CharRig] = {
    "shisi": CharRig(
        face=Ellipse(255, 278, 94, 84),
        eyes=[Ellipse(211, 305, 19, 16), Ellipse(289, 297, 19, 16)],
        mouth=Ellipse(255, 328, 10, 7),
    ),
    "alan": CharRig(
        face=Ellipse(255, 288, 86, 80),
        eyes=[Ellipse(214, 302, 17, 15), Ellipse(292, 300, 17, 15)],
        mouth=Ellipse(255, 332, 11, 8),
        # 银白发夹：浅灰金属
        ornament_ranges=[(170, 235, 170, 235, 170, 235)],
    ),
    "xiaoman": CharRig(
        face=Ellipse(258, 292, 80, 76),
        eyes=[Ellipse(221, 287, 15, 12), Ellipse(297, 287, 15, 12)],
        mouth=Ellipse(258, 316, 8, 5),
    ),
    "generic": CharRig(
        face=Ellipse(255, 286, 96, 84),
        eyes=[Ellipse(216, 308, 18, 15), Ellipse(291, 311, 18, 15)],
        mouth=Ellipse(255, 334, 10, 7),
        # 黄色蝴蝶结发带：暖黄
        ornament_ranges=[(180, 255, 145, 220, 60, 150)],
    ),
}


def classify_pixel(rig: CharRig, x: int, y: int, r: int, g: int, b: int, a: int) -> str:
    if a < 128:
        return ""
    for eye in rig.eyes:
        if eye.contains(x, y):
            return "eyes_open"
    if rig.mouth.contains(x, y):
        return "mouth"
    if rig.face.contains(x, y):
        if is_skin(r, g, b, a):
            return "face"
        if is_hair(r, g, b, a):
            return "front_hair"
        return "body"
    if in_ornament(r, g, b, rig.ornament_ranges):
        return "ornament"
    if is_hair(r, g, b, a):
        return "back_hair"
    return "body"


def split_layers(src: Image.Image, rig: CharRig) -> dict[str, Image.Image]:
    """按规则把原图拆成全画布透明层。"""
    src = src.convert("RGBA")
    px = src.load()
    layers: dict[str, Image.Image] = {
        name: Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0)) for name in STATE_LAYERS
    }
    out_px = {name: layers[name].load() for name in STATE_LAYERS}

    for y in range(CANVAS_H):
        for x in range(CANVAS_W):
            r, g, b, a = px[x, y]
            layer = classify_pixel(rig, x, y, r, g, b, a)
            if not layer:
                continue
            out_px[layer][x, y] = (r, g, b, a)
    return layers


def sample_face_skin(src: Image.Image, rig: CharRig) -> tuple[int, int, int]:
    """采样人脸椭圆内皮肤色，作为闭眼 / 开口层的底色。"""
    px = src.load()
    rs, gs, bs, n = 0, 0, 0, 0
    for y in range(CANVAS_H):
        for x in range(CANVAS_W):
            r, g, b, a = px[x, y]
            if rig.face.contains(x, y) and is_skin(r, g, b, a):
                rs += r
                gs += g
                bs += b
                n += 1
    if n == 0:
        return (247, 217, 196)
    return (rs // n, gs // n, bs // n)


def make_eyes_closed(src: Image.Image, rig: CharRig) -> Image.Image:
    """闭眼覆盖层：肤色填眼椭圆 + 两道下弯睫毛弧线。"""
    skin = sample_face_skin(src, rig)
    layer = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    lid = (90, 62, 50, 235)
    for eye in rig.eyes:
        # 肤色底（盖住睁开的眼白 / 虹膜）；外扩 3px 避免虹膜边缘漏出
        pad = 3
        draw.ellipse(
            [eye.cx - eye.rx - pad, eye.cy - eye.ry - pad, eye.cx + eye.rx + pad, eye.cy + eye.ry + pad],
            fill=skin + (255,),
        )
        # 闭合眼睑弧线：沿眼椭圆下缘下弯
        arc_box = [eye.cx - eye.rx, eye.cy - eye.ry * 0.55, eye.cx + eye.rx, eye.cy + eye.ry * 0.8]
        draw.arc(arc_box, start=15, end=165, fill=lid, width=3)
        # 外眼角小睫毛
        outer_x = eye.cx - eye.rx if eye.cx < rig.face.cx else eye.cx + eye.rx
        draw.line(
            [(outer_x, eye.cy), (outer_x + (-4 if outer_x < rig.face.cx else 4), eye.cy - 3)],
            fill=lid,
            width=2,
        )
    return layer


def make_mouth_open(rig: CharRig) -> Image.Image:
    """开口型覆盖层：深褐红椭圆 + 下唇暗部。"""
    layer = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    m = rig.mouth
    rx = m.rx * 0.8
    ry = m.ry * 0.8
    draw.ellipse(
        [m.cx - rx, m.cy - ry, m.cx + rx, m.cy + ry],
        fill=(150, 78, 74, 235),
    )
    draw.ellipse(
        [m.cx - rx * 0.6, m.cy, m.cx + rx * 0.6, m.cy + ry * 0.8],
        fill=(104, 50, 52, 235),
    )
    return layer


# ── 共享伪光照 ────────────────────────────────────────────

def make_lighting() -> dict[str, Image.Image]:
    """AO 软阴影 / 顶部高光 / 发丝流向柔条（全画布低透明度叠加层）。"""
    ao = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(ao)
    # 脸颊 / 下颌侧软阴影
    for (cx, cy, rx, ry, alpha) in [
        (255, 300, 96, 88, 46),
        (255, 380, 70, 40, 34),
    ]:
        draw.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=(96, 64, 48, alpha))

    highlight = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
    hdraw = ImageDraw.Draw(highlight)
    hdraw.ellipse([120, 150, 360, 330], fill=(255, 250, 240, 30))

    flow = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
    fdraw = ImageDraw.Draw(flow)
    for (x0, y0, x1, y1) in [
        (190, 180, 210, 260),
        (250, 170, 255, 250),
        (300, 185, 285, 265),
    ]:
        fdraw.line([(x0, y0), (x1, y1)], fill=(255, 244, 224, 26), width=3)

    return {"ao.png": ao, "highlight.png": highlight, "hair_flow.png": flow}


def build_ir() -> dict:
    """生成 layer_ir.json 结构：层序 / 锚点 / 遮挡 / 视差弹簧 / 状态映射。"""
    layers_meta = {
        "back_hair": {"z": 0, "depth": 0.55, "occludes": ["body"], "spring": {"stiffness": 120, "damping": 14}},
        "body": {"z": 1, "depth": 0.8, "occludes": [], "spring": {"stiffness": 100, "damping": 16}},
        "face": {"z": 2, "depth": 1.0, "occludes": [], "parallax": {"x": 1.0, "y": 1.0}},
        "eyes_open": {"z": 3, "depth": 1.0, "occludes": [], "gaze": {"maxX": 6, "maxY": 3}},
        "eyes_closed": {"z": 3, "depth": 1.0, "occludes": [], "gaze": {"maxX": 6, "maxY": 3}},
        "mouth": {"z": 4, "depth": 1.0, "occludes": []},
        "mouth_open": {"z": 4, "depth": 1.0, "occludes": []},
        "front_hair": {"z": 5, "depth": 1.12, "occludes": ["face", "eyes_open", "eyes_closed"],
                       "spring": {"stiffness": 90, "damping": 12}, "parallax": {"x": 1.15, "y": 1.1}},
        "ornament": {"z": 6, "depth": 1.2, "occludes": ["front_hair"],
                     "spring": {"stiffness": 70, "damping": 10}},
    }
    characters: dict[str, dict] = {}
    for ch, rig in RIGS.items():
        characters[ch] = {
            "anchors": {
                "face": {"x": rig.face.cx, "y": rig.face.cy, "rx": rig.face.rx, "ry": rig.face.ry},
                "eyes": [
                    {"x": e.cx, "y": e.cy, "rx": e.rx, "ry": e.ry} for e in rig.eyes
                ],
                "mouth": {"x": rig.mouth.cx, "y": rig.mouth.cy, "rx": rig.mouth.rx, "ry": rig.mouth.ry},
                "head": {"x": rig.face.cx, "y": rig.face.cy - 30},
            },
            "stateFlags": {
                "idle": {"blink": True, "breath": True, "spring": True, "gaze": True},
                "happy": {"blink": True, "breath": True, "spring": True, "gaze": True},
                "sleep": {"blink": False, "breath": True, "spring": False, "gaze": False},
                "read": {"blink": False, "breath": True, "spring": True, "gaze": True},
                "listen": {"blink": False, "breath": True, "spring": True, "gaze": True},
            },
        }
    return {
        "version": "2.0.0",
        "canvas": {"width": CANVAS_W, "height": CANVAS_H},
        "layerOrder": LAYER_ORDER,
        "layers": layers_meta,
        "blink": {"minIntervalMs": 2000, "maxIntervalMs": 5000, "closedMs": 120},
        "breath": {"scaleY": 1.03, "translateY": -3, "periodMs": 3200},
        "gaze": {"maxX": 6, "maxY": 3},
        "characters": characters,
    }


def composite(
    state_layers: dict[str, Image.Image],
    eyes_closed: Image.Image,
    mouth_open: Image.Image,
    include_mouth_open: bool = True,
) -> Image.Image:
    """按 z-order 合成一帧（用于 Android 预渲染帧 / 自检对照）。"""
    order = ["back_hair", "body", "face", "eyes_open", "eyes_closed", "mouth", "mouth_open", "front_hair", "ornament"]
    base = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
    overlay = {"eyes_closed": eyes_closed, "mouth_open": mouth_open}
    for name in order:
        if name == "mouth_open" and not include_mouth_open:
            continue
        layer = state_layers.get(name) or overlay.get(name)
        if layer is not None:
            base = Image.alpha_composite(base, layer)
    return base


def render_android_frames(layers_root: str, pets_root: str, nodpi_dirs: list[str], blink_states: set[str]) -> None:
    """把分层合成进 Android nodpi：base 帧（原图）+ blink 帧（闭眼，仅可眨眼状态）。"""
    for nodpi in nodpi_dirs:
        if not os.path.isdir(nodpi):
            continue
        for ch in CHARS:
            rig = RIGS[ch]
            eyes_closed = Image.open(os.path.join(layers_root, ch, "eyes_closed.png")).convert("RGBA")
            mouth_open = Image.open(os.path.join(layers_root, ch, "mouth_open.png")).convert("RGBA")
            for state in STATES:
                src = Image.open(os.path.join(pets_root, ch, f"{state}.png")).convert("RGBA")
                state_layers = split_layers(src, rig)
                base_name = f"pet_{ch}_{state}.png"
                src.save(os.path.join(nodpi, base_name))
                if state in blink_states:
                    blink = composite(state_layers, eyes_closed, mouth_open, include_mouth_open=False)
                    blink.save(os.path.join(nodpi, f"pet_{ch}_{state}_blink.png"))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--copy-to", help="额外复制到的 assets 根目录（如 C:\\agfb\\app\\assets）")
    args = parser.parse_args()

    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    pets_root = os.path.join(repo_root, "assets", "pets")
    layers_root = os.path.join(pets_root, "layers")
    os.makedirs(layers_root, exist_ok=True)

    ir = build_ir()

    for ch in CHARS:
        rig = RIGS[ch]
        ch_dir = os.path.join(layers_root, ch)
        os.makedirs(ch_dir, exist_ok=True)

        # rig 覆盖层（跨状态复用）
        eyes_closed_cache: Image.Image | None = None
        mouth_open = make_mouth_open(rig)

        for state in STATES:
            src_path = os.path.join(pets_root, ch, f"{state}.png")
            src = Image.open(src_path).convert("RGBA")
            if src.size != (CANVAS_W, CANVAS_H):
                src = src.resize((CANVAS_W, CANVAS_H), Image.LANCZOS)
            state_layers = split_layers(src, rig)
            state_dir = os.path.join(ch_dir, state)
            os.makedirs(state_dir, exist_ok=True)
            for name, layer in state_layers.items():
                layer.save(os.path.join(state_dir, f"{name}.png"))

            if eyes_closed_cache is None:
                eyes_closed_cache = make_eyes_closed(src, rig)
            eyes_closed_cache.save(os.path.join(ch_dir, "eyes_closed.png"))
            mouth_open.save(os.path.join(ch_dir, "mouth_open.png"))

    # 共享伪光照
    light_dir = os.path.join(layers_root, "_lighting")
    os.makedirs(light_dir, exist_ok=True)
    for name, img in make_lighting().items():
        img.save(os.path.join(light_dir, name))

    with open(os.path.join(layers_root, "layer_ir.json"), "w", encoding="utf-8") as f:
        json.dump(ir, f, ensure_ascii=False, indent=2)

    if args.copy_to:
        dst_layers = os.path.join(args.copy_to, "pets", "layers")
        if os.path.isdir(os.path.dirname(dst_layers)):
            if os.path.isdir(dst_layers):
                shutil.rmtree(dst_layers)
            shutil.copytree(layers_root, dst_layers)
            print(f"copied layers -> {dst_layers}")

    # Android 预渲染帧：repo app/android 与构建目录 C:\agfb\app\android 双写。
    blink_states = {
        state for state, flags in ir["characters"]["shisi"]["stateFlags"].items() if flags["blink"]
    }
    nodpi_dirs = [
        os.path.join(repo_root, "android", "app", "src", "main", "res", "drawable-nodpi"),
        r"C:\agfb\app\android\app\src\main\res\drawable-nodpi",
    ]
    render_android_frames(layers_root, pets_root, nodpi_dirs, blink_states)

    print(f"layers built at {layers_root}")


if __name__ == "__main__":
    main()
