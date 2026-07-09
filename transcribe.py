#!/usr/bin/env python3
"""transcribe.py — audio/video -> .srt + .txt offline (faster-whisper / SYSTRAN).

Vi sao ton tai (07-06): kho hoc-thuat co video thieu sub, va sub YouTube hay hong
moc gio (don ca transcript vao 1 cue). Tool nay cho transcript CHUAN MOC GIO tu chu.

Chay:
  $env:PYTHONUTF8=1; & D:\\AIM\\.venv\\Scripts\\python.exe D:\\AIM\\tools\\transcribe.py "<file.mp3|.mp4>" [--model small] [--device auto|cpu|cuda] [--lang en]

Ghi chu:
- GPU-first co GUARD: VALORANT dang chay -> tu roi ve CPU (luat 07-05, khong de game).
- cuda can cuBLAS/cuDNN he thong; thieu -> tu fallback CPU int8 (in [WARN]).
- Model tai tu HuggingFace lan dau (cache %USERPROFILE%\\.cache\\huggingface).
- ⚠ pip: faster-whisper khai bao dep `onnxruntime` (CPU) — CAM de pip keo no vao de
  onnxruntime-gpu==1.26 (GHIM) khong bi de namespace; da go 07-06, onnxruntime-gpu cung cap
  du module cho VAD. Cai them package moi xong PHAI verify CUDAExecutionProvider con song.
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path


def fmt_ts(t: float) -> str:
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}".replace(".", ",")


def valorant_running() -> bool:
    try:
        out = subprocess.run(["tasklist"], capture_output=True, text=True, timeout=15).stdout
        return "VALORANT" in out.upper()
    except Exception:
        return False  # khong chac -> coi nhu khong chay, cuda van co fallback


def _add_nvidia_dlls():
    """cuBLAS/cuDNN nam trong site-packages/nvidia/*/bin (pip wheel, khong tren PATH)
    -> tro tay cho ctranslate2 thay, khong can cai CUDA he thong."""
    import os

    base = Path(sys.executable).parent.parent / "Lib" / "site-packages" / "nvidia"
    for sub in ("cublas", "cudnn", "cuda_nvrtc"):
        d = base / sub / "bin"
        if d.is_dir():
            os.add_dll_directory(str(d))
            os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")


def load_model(name: str, device: str):
    _add_nvidia_dlls()
    from faster_whisper import WhisperModel

    attempts = []
    if device in ("auto", "cuda"):
        if valorant_running():
            print("[GUARD] VALORANT dang chay -> dung CPU (khong de game)")
        else:
            attempts.append(("cuda", "float16"))
    if device != "cuda":
        attempts.append(("cpu", "int8"))
    last = None
    import numpy as np

    for dev, ct in attempts:
        try:
            m = WhisperModel(name, device=dev, compute_type=ct)
            # warmup 1s im lang: cuda co the load OK nhung chet o inference dau
            # (thieu cublas64_12.dll) -> ep loi lo ra NGAY de con fallback CPU
            list(m.transcribe(np.zeros(16000, dtype=np.float32), language="en")[0])
            print(f"[MODEL] {name} device={dev} compute={ct}")
            return m
        except Exception as e:
            print(f"[WARN] {dev} fail ({type(e).__name__}) -> thu tiep")
            last = e
    raise SystemExit(f"Khong load duoc model: {last}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("inputs", nargs="+")
    ap.add_argument("--model", default="small", help="tiny/base/small/medium/large-v3/large-v3-turbo")
    ap.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"])
    ap.add_argument("--lang", default=None, help="vd 'en'; bo trong = tu do")
    ap.add_argument("--out", default=None, help="thu muc output (mac dinh canh file goc)")
    a = ap.parse_args()

    model = load_model(a.model, a.device)
    for inp in a.inputs:
        p = Path(inp)
        if not p.exists():
            print(f"[SKIP] khong thay: {p}")
            continue
        outdir = Path(a.out) if a.out else p.parent
        outdir.mkdir(parents=True, exist_ok=True)
        stem = outdir / (p.stem + ".whisper")
        t0 = time.time()
        segments, info = model.transcribe(str(p), language=a.lang, vad_filter=True)
        srt_lines, txt_lines = [], []
        n = 0
        for seg in segments:
            n += 1
            srt_lines += [str(n), f"{fmt_ts(seg.start)} --> {fmt_ts(seg.end)}", seg.text.strip(), ""]
            txt_lines.append(seg.text.strip())
        (stem.with_suffix(".whisper.srt")).write_text("\n".join(srt_lines), encoding="utf-8")
        (stem.with_suffix(".whisper.txt")).write_text("\n".join(txt_lines), encoding="utf-8")
        dur = getattr(info, "duration", 0.0) or 0.0
        dt = time.time() - t0
        speed = f"{dur / dt:.1f}x" if dt > 0 else "?"
        print(f"[OK] {p.name}: {n} cue, audio {dur/60:.1f}', mat {dt/60:.1f}' ({speed} realtime), lang={info.language} p={info.language_probability:.2f}")
        print(f"     -> {stem.with_suffix('.whisper.srt')}")


if __name__ == "__main__":
    sys.exit(main())
