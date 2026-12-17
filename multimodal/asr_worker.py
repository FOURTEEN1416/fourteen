"""一次性 ASR helper：被 ASRHandler 子进程模式调用（`AGF_ASR_SUBPROCESS=1`）。

用法：``python -m multimodal.asr_worker <wav_path>``

- 模型目录自动发现 ``*.onnx`` 与 ``tokens.txt``（环境变量 ``AGF_ASR_MODEL_DIR`` 优先，
  默认 ``/opt/ai-girlfriend/models/sense-voice``）。
- stdout 输出 ``{"text": "..."}``；模型 / 解码失败退出码非 0，stderr 记原因。
- 进程结束即释放模型内存，不在 in-process 常驻。
"""

from __future__ import annotations

import json
import os
import sys
import wave
from pathlib import Path


def main() -> int:
    if len(sys.argv) < 2:
        return 2
    wav_path = sys.argv[1]
    model_dir = Path(
        os.environ.get("AGF_ASR_MODEL_DIR") or "/opt/ai-girlfriend/models/sense-voice"
    )
    try:
        import numpy as np
        import sherpa_onnx

        onnx = next(model_dir.glob("*.onnx"), None)
        tokens = model_dir / "tokens.txt"
        if onnx is None or not tokens.exists():
            print(json.dumps({"text": "", "error": "model missing"}), file=sys.stderr)
            return 1
        recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(onnx),
            tokens=str(tokens),
            num_threads=1,
            sample_rate=16000,
            decoding_method="greedy_search",
            provider="cpu",
            language="zh",
            use_itn=True,
        )
        with wave.open(wav_path, "rb") as wf:
            sample_rate = wf.getframerate()
            frames = wf.readframes(wf.getnframes())
        samples = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
        stream = recognizer.create_stream()
        stream.accept_waveform(sample_rate, samples)
        recognizer.decode_stream(stream)
        text = stream.result.text.strip()
        print(json.dumps({"text": text}, ensure_ascii=False))
        return 0
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"text": "", "error": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
