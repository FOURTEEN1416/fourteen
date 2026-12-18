"""ASR helper：常驻 worker（推荐，``--server``）与一次性调试入口。

用法：
- 常驻：``python -m multimodal.asr_worker --server``，模型只加载一次；stdin 每行
  ``{"id": 1, "path": "/tmp/x.wav"}``，stdout 回一行 ``{"id": 1, "text": "..."}``；
  加载完成先输出 ``{"ready": true}``。由 ``multimodal.asr_pool`` 管理生命周期。
- 一次：``python -m multimodal.asr_worker <wav_path>``，stdout 输出 ``{"text": "..."}``。
"""

from __future__ import annotations

import json
import os
import sys
import wave
from pathlib import Path


def _load_recognizer() -> object:
    import sherpa_onnx

    model_dir = Path(
        os.environ.get("AGF_ASR_MODEL_DIR") or "/opt/ai-girlfriend/models/sense-voice"
    )
    onnx = next(model_dir.glob("*.onnx"), None)
    tokens = model_dir / "tokens.txt"
    if onnx is None or not tokens.exists():
        raise FileNotFoundError(f"model missing under {model_dir}")
    return sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(onnx),
        tokens=str(tokens),
        num_threads=1,
        sample_rate=16000,
        decoding_method="greedy_search",
        provider="cpu",
        language="zh",
        use_itn=True,
    )


def _decode(recognizer: object, wav_path: str) -> str:
    import numpy as np

    with wave.open(wav_path, "rb") as wf:
        sample_rate = wf.getframerate()
        frames = wf.readframes(wf.getnframes())
    samples = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    stream = recognizer.create_stream()  # type: ignore[attr-defined]
    stream.accept_waveform(sample_rate, samples)
    recognizer.decode_stream(stream)  # type: ignore[attr-defined]
    return str(stream.result.text or "").strip()


def _serve() -> int:
    try:
        recognizer = _load_recognizer()
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ready": False, "error": str(exc)}), flush=True)
        return 1
    print(json.dumps({"ready": True}), flush=True)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req_id = None
        try:
            req = json.loads(line)
            req_id = req.get("id")
            if req.get("cmd") == "quit":
                break
            text = _decode(recognizer, str(req.get("path") or ""))
            print(json.dumps({"id": req_id, "text": text}, ensure_ascii=False), flush=True)
        except Exception as exc:  # noqa: BLE001
            print(
                json.dumps({"id": req_id, "text": "", "error": str(exc)}, ensure_ascii=False),
                flush=True,
            )
    return 0


def main() -> int:
    if "--server" in sys.argv[1:]:
        return _serve()
    if len(sys.argv) < 2:
        return 2
    wav_path = sys.argv[1]
    try:
        recognizer = _load_recognizer()
        print(json.dumps({"text": _decode(recognizer, wav_path)}, ensure_ascii=False))
        return 0
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"text": "", "error": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
