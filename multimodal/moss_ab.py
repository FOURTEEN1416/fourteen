"""MOSS 接入 A/B 实测命令行（脚手架，拿到 MOSS_API_KEY 后直接跑）。

用法（API Key 只放服务端环境变量 MOSS_API_KEY）：
    python -m multimodal.moss_ab check
    python -m multimodal.moss_ab image ./probe.jpg --prompt "描述这张图片"
    python -m multimodal.moss_ab video ./probe.mp4 --prompt "按时间顺序描述视频里发生了什么"
    python -m multimodal.moss_ab vl-realtime ./probe.mp4 --frames 5
    python -m multimodal.moss_ab live-probe [--voice-id <voice_id>]

所有命令输出 JSON：{"ok": true, "elapsed_ms": ..., "result": {...}}。
未设置 MOSS_API_KEY 时不会发起网络请求，直接以退出码 2 返回。
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from multimodal.moss_client import (
    MossConfig,
    MossError,
    MossMediaSource,
    MossVLClient,
)
from multimodal.moss_live import probe_live
from multimodal.moss_realtime import MossVLRealtimeClient

DEFAULT_IMAGE_PROMPT = (
    "列出你在这张图片里看到的事实要素：场景/地点、人物（外貌动作表情）、"
    "物品、文字内容、氛围，用不超过150字的中文短句罗列；只写看得见的事实。"
)
DEFAULT_VIDEO_PROMPT = (
    "请按时间顺序简洁描述视频里的主要场景、人物动作和变化，不超过150字，用中文短句。"
)


def _require_key(config: MossConfig) -> None:
    if not config.configured:
        raise MossError(
            "MOSS_API_KEY 未配置：先写入服务端环境变量 MOSS_API_KEY 再运行",
            code="missing_api_key",
        )


def extract_jpeg_frames(video_path: str, count: int = 5) -> list[bytes]:
    """用 ffmpeg 均匀抽取 count 张 JPEG 帧（供 VL-Realtime 协议实测）。"""
    count = max(1, min(5, int(count)))
    src = Path(video_path)
    if not src.is_file():
        raise FileNotFoundError(f"视频不存在: {video_path}")
    with tempfile.TemporaryDirectory(prefix="moss_frames_") as tmp:
        out_pattern = str(Path(tmp) / "frame_%02d.jpg")
        # fps 过滤按目标帧数近似等间隔抽帧
        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(src),
            "-vf",
            "fps=2,scale='min(960,iw)':-2",
            "-vframes",
            str(count),
            "-q:v",
            "4",
            out_pattern,
        ]
        subprocess.run(cmd, check=True, timeout=60)  # noqa: S603
        frames = [p.read_bytes() for p in sorted(Path(tmp).glob("frame_*.jpg"))]
    if not frames:
        raise RuntimeError("ffmpeg 没有抽出任何帧")
    return frames[:count]


def _read_bytes(path: str) -> tuple[bytes, str]:
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"文件不存在: {path}")
    return p.read_bytes(), p.name


async def run_check(config: MossConfig) -> dict[str, Any]:
    _require_key(config)
    async with MossVLClient(config) as client:
        models = await client.list_models()
    wanted = {
        "moss-vl-1.0": config.vl_model,
        "moss-vl-realtime-1.0": config.vl_realtime_model,
        "moss-live-1.1": config.live_model,
    }
    return {
        "models_total": len(models),
        "wanted": {name: any(m == name or m.startswith(f"{name}-") for m in models) for name in wanted},
        "models": models,
    }


async def run_image(
    config: MossConfig, path: str, prompt: str, *, max_output_tokens: int = 1024
) -> dict[str, Any]:
    _require_key(config)
    data, filename = _read_bytes(path)
    async with MossVLClient(config) as client:
        result = await client.understand_image(
            prompt,
            MossMediaSource.from_bytes(data, filename),
            max_output_tokens=max_output_tokens,
        )
    return result.to_dict()


async def run_video(
    config: MossConfig, path: str, prompt: str, *, max_output_tokens: int = 1024
) -> dict[str, Any]:
    _require_key(config)
    data, filename = _read_bytes(path)
    async with MossVLClient(config) as client:
        result = await client.understand_video(
            prompt,
            MossMediaSource.from_bytes(data, filename),
            max_output_tokens=max_output_tokens,
        )
    return result.to_dict()


async def run_vl_realtime(
    config: MossConfig, path: str, prompt: str, *, frames: int = 5
) -> dict[str, Any]:
    _require_key(config)
    jpeg_frames = await asyncio.to_thread(extract_jpeg_frames, path, frames)
    client = MossVLRealtimeClient(config)
    result = await client.describe_frames(jpeg_frames, prompt)
    return result.to_dict()


async def run_live_probe(config: MossConfig, *, user: str, voice_id: str | None) -> dict[str, Any]:
    _require_key(config)
    return await probe_live(config, user=user, voice_id=voice_id)


def _default_prompt(kind: str) -> str:
    return DEFAULT_IMAGE_PROMPT if kind == "image" else DEFAULT_VIDEO_PROMPT


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m multimodal.moss_ab")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="查询当前 Key 可用模型并核对三个 MOSS 模型是否在列")

    p_image = sub.add_parser("image", help="MOSS-VL-1.0 图片理解实测")
    p_image.add_argument("path")
    p_image.add_argument("--prompt", default=DEFAULT_IMAGE_PROMPT)
    p_image.add_argument("--max-output-tokens", type=int, default=1024)

    p_video = sub.add_parser("video", help="MOSS-VL-1.0 视频理解实测")
    p_video.add_argument("path")
    p_video.add_argument("--prompt", default=DEFAULT_VIDEO_PROMPT)
    p_video.add_argument("--max-output-tokens", type=int, default=1024)

    p_rt = sub.add_parser("vl-realtime", help="MOSS-VL-Realtime-1.0 连续帧理解实测")
    p_rt.add_argument("path")
    p_rt.add_argument("--prompt", default=DEFAULT_VIDEO_PROMPT)
    p_rt.add_argument("--frames", type=int, default=5)

    p_live = sub.add_parser("live-probe", help="MOSS-Live-1.1 握手 / 配置连通性探针")
    p_live.add_argument("--user", default="moss_probe")
    p_live.add_argument("--voice-id", default=None)
    return parser


async def _dispatch(args: argparse.Namespace, config: MossConfig) -> dict[str, Any]:
    if args.command == "check":
        return await run_check(config)
    if args.command == "image":
        return await run_image(config, args.path, args.prompt, max_output_tokens=args.max_output_tokens)
    if args.command == "video":
        return await run_video(config, args.path, args.prompt, max_output_tokens=args.max_output_tokens)
    if args.command == "vl-realtime":
        return await run_vl_realtime(config, args.path, args.prompt, frames=args.frames)
    if args.command == "live-probe":
        return await run_live_probe(config, user=args.user, voice_id=args.voice_id)
    raise ValueError(f"未知命令: {args.command}")


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    config = MossConfig.from_env()
    started = time.perf_counter()
    try:
        result = asyncio.run(_dispatch(args, config))
    except MossError as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": {
                        "message": str(exc),
                        "code": exc.code,
                        "status_code": exc.status_code,
                    },
                },
                ensure_ascii=False,
            )
        )
        return 2 if exc.code == "missing_api_key" else 1
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": {"message": str(exc)}}, ensure_ascii=False))
        return 1
    print(
        json.dumps(
            {
                "ok": True,
                "elapsed_ms": round((time.perf_counter() - started) * 1000),
                "result": result,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


# 供外部调用（例如后续 BFF A/B 路由）复用：直接传字节并返回结果字典
async def describe_image_bytes(
    data: bytes, filename: str, prompt: str, *, config: MossConfig | None = None
) -> dict[str, Any]:
    cfg = config or MossConfig.from_env()
    async with MossVLClient(cfg) as client:
        result = await client.understand_image(
            prompt, MossMediaSource.from_bytes(data, filename)
        )
    return result.to_dict()


async def describe_video_bytes(
    data: bytes, filename: str, prompt: str, *, config: MossConfig | None = None
) -> dict[str, Any]:
    cfg = config or MossConfig.from_env()
    async with MossVLClient(cfg) as client:
        result = await client.understand_video(
            prompt, MossMediaSource.from_bytes(data, filename)
        )
    return result.to_dict()


# 兼容可选的 data URL 输入（图片帧调试用）
def bytes_to_data_url(data: bytes, mime: str = "image/jpeg") -> str:
    return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")


if __name__ == "__main__":
    sys.exit(main())
