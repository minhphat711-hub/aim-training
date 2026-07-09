#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
clip_frames.py — DẢI-FRAME (film-strip) cho mắt-máy đọc CHUYỂN ĐỘNG qua chuỗi ảnh tĩnh.

Ý tưởng: một CLIP ngắn [t0,t1] của VOD được lấy mẫu thành n frame, ghép NGANG thành
MỘT hàng (như cuộn phim / video-chậm), mỗi ô có:
  - timestamp góc trên-trái (giây-video THẬT, để mắt-máy neo mốc-giờ),
  - chấm VÀNG ngay tâm-màn = crosshair-center (Valorant/TacFPS crosshair luôn giữa màn).
Vision-model đọc trái→phải sẽ thấy ĐỊCH DI CHUYỂN thế nào và TÂM có bám theo không —
thứ mà một frame đơn KHÔNG lộ ra. Đây là "mắt-máy xem clip", KHÔNG phán over/under,
KHÔNG kết luận hit/miss (mù target) — chỉ dựng bằng-chứng-chuyển-động để mắt đọc.

Vì sao tồn tại: eye-audit một-frame chỉ thấy khoảnh-khắc-bóp, không thấy ĐỊCH đang chạy hay
đứng, tâm đang đuổi hay đã settle. Dải-frame cho mắt "tua chậm" pha đó bằng ảnh tĩnh —
đọc được motion mà không cần chèn video vào context.

Usage:
  python clip_frames.py --video CLIP.mp4 --t0 61.7 --t1 62.7 [--n 8]
                        [--fps-mode even] [--out X.png]
                        [--crop-w 0] [--crop-h 0] [--label ""]

  --t0/--t1   : cửa-sổ giây-VIDEO (đã cộng offset nếu neo từ mouse-time — tool này ăn giây-video).
  --n         : số ô trong dải (mặc-định 8).
  --fps-mode  : 'even' = chia đều [t0,t1] thành n mốc (mặc-định; hiện chỉ có even).
  --crop-w/h  : 0 = full-frame; >0 = crop giữa-màn WxH (soi gần crosshair, đỡ nhiễu rìa).
  --out       : PNG dải ngang. Mặc-định <scratch>/clip_frames.png.
  --label     : nhãn phụ in trên suptitle (vd 'opener t75 #7').

KHÔNG cần mouse.csv — thuần video + ffmpeg. Sync/offset là việc của người gọi (truyền t0/t1
đã ở giây-video). Deterministic: cùng input → cùng ảnh.
"""
import argparse
import os
import subprocess
import sys
import tempfile


def probe_wh(video):
    """Lấy (W,H) video; fallback 1920x1080."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-of", "csv=p=0", video],
            capture_output=True, text=True).stdout.strip()
        W, H = [int(x) for x in out.split(",")[:2]]
        return W, H
    except Exception:
        return 1920, 1080


def probe_dur(video):
    """Lấy duration giây; 0 nếu không đọc được."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", video],
            capture_output=True, text=True).stdout.strip()
        return float(out)
    except Exception:
        return 0.0


def main():
    ap = argparse.ArgumentParser(
        description="Dựng dải-frame ngang từ một clip [t0,t1] cho mắt-máy đọc chuyển-động.")
    ap.add_argument("--video", required=True, help="đường dẫn VOD (mp4)")
    ap.add_argument("--t0", type=float, required=True, help="đầu cửa-sổ (giây-video)")
    ap.add_argument("--t1", type=float, required=True, help="cuối cửa-sổ (giây-video)")
    ap.add_argument("--n", type=int, default=8, help="số ô trong dải (>=2)")
    ap.add_argument("--fps-mode", dest="fps_mode", default="even",
                    choices=["even"], help="cách rải mốc (even = chia đều)")
    ap.add_argument("--crop-w", dest="crop_w", type=int, default=0,
                    help="0=full-frame; >0 crop giữa-màn rộng W")
    ap.add_argument("--crop-h", dest="crop_h", type=int, default=0,
                    help="0=full-frame; >0 crop giữa-màn cao H")
    ap.add_argument("--label", default="", help="nhãn phụ trên suptitle")
    ap.add_argument("--out", default=None,
                    help="PNG dải ngang xuất ra; bỏ trống = file tạm per-run "
                         "(07-06 W-D: default %%TEMP%%\\clip_frames.png cố định đè nhau khi 2 doer song song)")
    a = ap.parse_args()
    if a.out is None:
        fd, a.out = tempfile.mkstemp(prefix="clip_frames_", suffix=".png")
        os.close(fd)
        print(f"[WARN] --out trống -> per-run {a.out}", file=sys.stderr)

    if a.t1 <= a.t0:
        print(f"[ERR] t1 ({a.t1}) phải > t0 ({a.t0})", file=sys.stderr)
        sys.exit(2)
    if a.n < 2:
        print(f"[ERR] --n phải >=2 (đang {a.n})", file=sys.stderr)
        sys.exit(2)
    if not os.path.isfile(a.video):
        print(f"[ERR] không thấy video: {a.video}", file=sys.stderr)
        sys.exit(2)

    import numpy as np
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import image as mpimg

    W, H = probe_wh(a.video)
    dur = probe_dur(a.video)

    # crop giữa-màn (crosshair luôn tâm-màn) — nếu bật
    crop_vf = None
    if a.crop_w > 0 and a.crop_h > 0:
        cw = min(a.crop_w, W)
        ch = min(a.crop_h, H)
        x0 = max(0, (W - cw) // 2)
        y0 = max(0, (H - ch) // 2)
        crop_vf = f"crop={cw}:{ch}:{x0}:{y0}"
        disp_w, disp_h = cw, ch
    else:
        disp_w, disp_h = W, H

    # rải n mốc đều trong [t0,t1] (bao gồm 2 đầu)
    ts = list(np.linspace(a.t0, a.t1, a.n))
    if dur > 0:
        clipped = [t for t in ts if t > dur]
        if clipped:
            print(f"[warn] {len(clipped)}/{a.n} mốc vượt duration ({dur:.2f}s) -> ô đó có thể trống",
                  file=sys.stderr)

    tmpdir = tempfile.mkdtemp(prefix="clip_frames_")
    frames = []
    for i, vt in enumerate(ts):
        fp = os.path.join(tmpdir, f"f{i}.png")
        cmd = ["ffmpeg", "-y", "-ss", f"{vt:.3f}", "-i", a.video, "-frames:v", "1"]
        if crop_vf:
            cmd += ["-vf", crop_vf]
        cmd += [fp]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        ok = os.path.exists(fp) and os.path.getsize(fp) > 0
        frames.append((fp, vt, ok))

    n_ok = sum(1 for _, _, ok in frames if ok)
    if n_ok == 0:
        print("[ERR] không trích được frame nào (t0/t1 ngoài video?).", file=sys.stderr)
        sys.exit(1)

    # dựng dải NGANG: 1 hàng, n cột
    cell_w = 3.0
    cell_h = cell_w * (disp_h / max(1, disp_w))
    fig, axes = plt.subplots(1, a.n, figsize=(cell_w * a.n, cell_h + 0.6))
    fig.patch.set_facecolor("#0b0f17")
    axes = np.atleast_1d(axes).ravel()

    cx, cy = disp_w / 2.0, disp_h / 2.0
    for i, (fp, vt, ok) in enumerate(frames):
        ax = axes[i]
        ax.axis("off")
        if ok:
            ax.imshow(mpimg.imread(fp))
            # chấm VÀNG tâm-màn = crosshair-center + gạch chữ-thập nhỏ
            ax.scatter([cx], [cy], s=70, facecolors="none",
                       edgecolors="#f59e0b", linewidths=1.4, zorder=5)
            ax.plot([cx - 12, cx + 12], [cy, cy], color="#f59e0b", lw=0.8, zorder=5)
            ax.plot([cx, cx], [cy - 12, cy + 12], color="#f59e0b", lw=0.8, zorder=5)
            # timestamp góc trên-trái
            ax.text(0.03, 0.97, f"{vt:.2f}s", transform=ax.transAxes,
                    color="#fde68a", fontsize=8.5, family="monospace",
                    va="top", ha="left",
                    bbox=dict(boxstyle="round,pad=0.2", fc="#0b0f17", ec="none", alpha=0.75),
                    zorder=6)
            # số thứ-tự ô (đọc trái->phải)
            ax.text(0.97, 0.03, f"#{i+1}", transform=ax.transAxes,
                    color="#94a3b8", fontsize=7.5, family="monospace",
                    va="bottom", ha="right", zorder=6)
        else:
            ax.text(0.5, 0.5, f"(trống)\n{vt:.2f}s", transform=ax.transAxes,
                    color="#64748b", fontsize=8, family="monospace",
                    va="center", ha="center")
        ax.set_xlim(0, disp_w)
        ax.set_ylim(disp_h, 0)  # ảnh: gốc trên-trái

    dt = a.t1 - a.t0
    sub = f"CLIP-STRIP  {a.t0:.2f}->{a.t1:.2f}s  (Δ{dt:.2f}s, n={a.n})  đọc TRÁI→PHẢI như video-chậm — chấm vàng = tâm-màn"
    if a.label:
        sub = f"[{a.label}]  " + sub
    fig.suptitle(sub, color="#e2e8f0", fontsize=10.5, family="monospace")
    fig.subplots_adjust(left=0.005, right=0.995, top=0.86, bottom=0.02, wspace=0.03)

    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    fig.savefig(a.out, dpi=120, facecolor="#0b0f17")
    plt.close(fig)
    print(f"-> {a.out}  ({n_ok}/{a.n} ô có frame)")


if __name__ == "__main__":
    main()
