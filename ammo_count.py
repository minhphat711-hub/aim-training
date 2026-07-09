# -*- coding: utf-8 -*-
"""ammo_count.py — kênh đếm-viên CHÂN LÝ từ OCR đồng-hồ-đạn HUD Valorant (07-06).

Với MỖI click trái (buttonflags parse ĐÚNG LUẬT: cờ 1=down-event, 2=up-event — KHÔNG
state-machine, hold_p50<20ms = parse sai), OCR ammo tại (down_video - pre) và (up_video + post):
  n_bullets_ammo = ammo_before - ammo_after   (mỗi viên tụt 1 đạn)
  after > before  → RELOAD giữa cửa   → flag=reload, n=NULL (không bịa)
  OCR fail/HUD khuất → flag=no_read,  n=NULL

Ammo HUD @1920x1080: crop x=1270..1740 y=955..1060, hiển thị "MAG ⁝ RESERVE" (vd "23 ⁝ 50").
Chỉ lấy số TRÁI (magazine) = token đầu sau OCR digits-whitelist. Threshold gray=210 (CUBIC ×5)
= sweet-spot tách chữ-trắng khỏi nền đỏ muzzle; fallback 150/190 khi câm. Đo thật t103: 5/5 mốc
chân-lý-mắt khớp (ammo 186.30=23 · 186.90=21 · 376.45=24 · 376.85=22 · 377.10=21).

video_t = mouse_t + offset (giống bullet_audio). ffmpeg -ss cho seek chính-xác (cv2 POS_MSEC snap
keyframe — bài học repo). Đổi HUD/scale → chỉnh ROI (hằng CROP_* dưới).

⚠ CAVEAT (đo thật t103/t106): kênh này TIN khi frame sạch (mắt Phát chọn mốc tĩnh → 5/5 khớp),
nhưng click-triggered frame hay rơi vào MUZZLE-FLASH đỏ → OCR nhảy loạn (đo thật quanh 119.2s:
đọc 2/24/2/0/24 trong 0.5s). Hệ quả: read_pct THẤP (t103 30%, t106 22% — combat DM nhiều nền đỏ)
+ n thường LỆCH THẤP vs audio (before≈after cùng frame đỏ → delta bị nén; t103 agreement audio-clean
chỉ ~48%, ammo≤audio hệ thống). Tap-fire DÀY cũng vượt trần: after (up+post) lẹm sang viên click kế
→ cap next-click cứu một phần, phần còn lại chặn bằng guard vật-lý-cò (n>hold×nhịp-max → no_read,
không bịa). Dùng ammo làm GROUND-TRUTH-cửa-sạch/đối-chứng, KHÔNG thay audio cho per-shot combat.
"""
from __future__ import annotations
import argparse, csv, json, os, subprocess, sys, tempfile, time

import cv2
import numpy as np

sys.path.insert(0, r"D:\AIM\skills\fight-zones\scripts")
from read_csv import load as load_mouse  # noqa: E402

TESS = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
CROP_Y0, CROP_Y1, CROP_X0, CROP_X1 = 955, 1060, 1270, 1740  # ammo HUD @1920x1080
THRESHOLDS = (210, 150, 190)  # 210 = sweet-spot (nền đỏ); còn lại = fallback khi câm
MAG_MAX = 40  # magazine tối-đa mọi súng Valorant ~31 → token0>40 = mag dính reserve (OCR không space), loại
NEXTCLICK_GUARD = 0.080  # cửa 'after' đóng ≥80ms trước down click kế (viên kế chưa nổ) — bài học bullet_audio
MAX_FIRE_RATE = 13.9     # viên/giây tối-đa (refractory 72ms, bullet_audio) → sàn chống misread/reload lọt cửa


def click_windows(mouse):
    """(down_s, up_s) mỗi click trái, đồng hồ MOUSE (giây). up thiếu → +50ms.
    buttonflags = CỜ SỰ KIỆN (1=down, 2=up), KHÔNG phải trạng thái (CLAUDE.md §buttonflags)."""
    _, samples = load_mouse(mouse)  # (t_ms, dx, dy, flags), sort theo t
    downs, ups = [], []
    for t, _dx, _dy, fl in samples:
        if fl & 1:
            downs.append(t / 1000.0)
        elif fl & 2:
            ups.append(t / 1000.0)
    out, j = [], 0
    for d in downs:
        while j < len(ups) and ups[j] <= d:
            j += 1
        u = ups[j] if j < len(ups) else d + 0.050
        out.append((d, u))
    return out


def grab(video, t, tmpdir):
    p = os.path.join(tmpdir, f"am_{t:010.3f}.png")
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", video,
                        "-frames:v", "1", "-y", p], capture_output=True)
    if r.returncode != 0:
        return None
    return cv2.imread(p)


def _ocr_token0(gt):
    """OCR ảnh nhị-phân → token số đầu tiên (magazine) hoặc None."""
    p = tempfile.mktemp(suffix=".png")
    cv2.imwrite(p, gt)
    r = subprocess.run([TESS, p, "stdout", "--psm", "6",
                        "-c", "tessedit_char_whitelist=0123456789 "],
                       capture_output=True, text=True)
    os.remove(p)
    toks = r.stdout.split()
    if not toks:
        return None
    n = int(toks[0])
    return n if n <= MAG_MAX else None  # >MAG_MAX = dính reserve (thiếu space) → thử threshold kế


def read_ammo(frame):
    """Số đạn magazine (số TRÁI) từ frame, hoặc None nếu OCR câm mọi threshold."""
    if frame is None:
        return None
    g = cv2.cvtColor(frame[CROP_Y0:CROP_Y1, CROP_X0:CROP_X1], cv2.COLOR_BGR2GRAY)
    g = cv2.resize(g, None, fx=5, fy=5, interpolation=cv2.INTER_CUBIC)
    for th in THRESHOLDS:
        _, gt = cv2.threshold(g, th, 255, cv2.THRESH_BINARY_INV)
        gt = cv2.copyMakeBorder(gt, 40, 40, 40, 40, cv2.BORDER_CONSTANT, value=255)
        n = _ocr_token0(gt)
        if n is not None:
            return n
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True)
    ap.add_argument("--mouse", required=True)
    ap.add_argument("--offset", type=float, required=True, help="video_t = mouse_t + offset (giây)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--pre-ms", type=float, default=80.0, help="đọc ammo tại down - pre (ms)")
    ap.add_argument("--post-ms", type=float, default=250.0, help="đọc ammo tại up + post (ms)")
    args = ap.parse_args()

    t0 = time.time()
    os.makedirs(args.out, exist_ok=True)
    pre, post = args.pre_ms / 1000.0, args.post_ms / 1000.0

    # thời lượng video → bỏ click rơi ngoài VOD
    cap = cv2.VideoCapture(args.video)
    dur = (cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0) / (cap.get(cv2.CAP_PROP_FPS) or 60.0)
    cap.release()

    wins = click_windows(args.mouse)
    rows = []
    n_read = reloads = bullets_total = 0

    with tempfile.TemporaryDirectory() as td:
        for ci, (d_m, u_m) in enumerate(wins):
            d_v, u_v = d_m + args.offset, u_m + args.offset
            t_before, t_after = d_v - pre, u_v + post
            # đóng cửa 'after' TRƯỚC viên của click kế (down_kế - guard) → không đếm lẹm sang
            # viên click sau khi tap-fire dày (chân-lý t103: click 376.571 phải đọc after tại
            # ~376.85=22, không phải 376.92=21 của click kế).
            if ci + 1 < len(wins):
                next_dv = wins[ci + 1][0] + args.offset
                t_after = min(t_after, next_dv - NEXTCLICK_GUARD)
            t_after = max(t_after, u_v)  # after không lùi trước up (cửa tối-thiểu)
            if t_before < 0 or t_after > dur:  # cửa rơi ngoài video
                continue
            before = read_ammo(grab(args.video, t_before, td))
            after = read_ammo(grab(args.video, t_after, td))
            if before is None or after is None:
                flag, n = "no_read", None
            elif after > before:
                flag, n = "reload", None          # nạp giữa cửa → không đếm được
                reloads += 1
            elif before - after > 1 + (u_m - d_m) * MAX_FIRE_RATE + 1:
                # tụt nhiều hơn vật-lý-cò cho phép (hold × nhịp-max) → misread/reload lọt cửa → không bịa
                flag, n = "no_read", None
            else:
                flag, n = "ok", before - after     # mỗi viên tụt 1
                n_read += 1
                bullets_total += n
            rows.append((d_v, (u_m - d_m) * 1000.0, n, before, after, flag))

    csv_path = os.path.join(args.out, "ammo.csv")
    with open(csv_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["t_down_video", "hold_ms", "n_bullets_ammo", "ammo_before", "ammo_after", "flag"])
        for d_v, hold, n, b, a, flag in rows:
            w.writerow([f"{d_v:.3f}", f"{hold:.1f}",
                        "" if n is None else n,
                        "" if b is None else b,
                        "" if a is None else a, flag])

    n_clicks = len(rows)
    summary = {
        "n_clicks": n_clicks,
        "read_pct": round(100.0 * n_read / n_clicks, 1) if n_clicks else 0.0,
        "bullets_total_ammo": bullets_total,
        "reloads": reloads,
        "runtime_s": round(time.time() - t0, 1),
    }
    with open(os.path.join(args.out, "summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=2)

    print(json.dumps(summary, ensure_ascii=False))
    print("->", csv_path)


if __name__ == "__main__":
    main()
