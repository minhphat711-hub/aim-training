# -*- coding: utf-8 -*-
"""kill_reconcile.py — QC kill-count bằng 2 kênh video-native ĐỘC LẬP với kill_mark (07-05, NANG_CAP P1-6).

KÊNH A (--times): OCR số kill của Phát trên leaderboard top-bar DM FFA.
  Slot của Phát = portrait có VẠCH TEAL dưới chân (nhận bằng màu, không cần biết rank).
  Số kill = chữ trắng cạnh phải portrait. Ra: kills(t) + so với km ≤ t → recall km.
KÊNH B (--banners): quét banner "SINGLE/DOUBLE/... KILL" giữa-dưới màn @2fps
  (pre-filter đếm pixel trắng → chỉ OCR frame ứng viên) → danh sách kill-event độc lập, so km.

Chỉ cho DM FFA HUD tiếng Việt 1920x1080 (layout t103). Đổi HUD/scale → chỉnh ROI.
ffmpeg -ss cho seek chính-xác (cv2 POS_MSEC snap keyframe — bài học repo).
Validate lần đầu: t103 t=330 kỳ vọng 25 (mắt-Fable đã đọc frame đó).
"""
import argparse, csv, os, subprocess, sys, tempfile

import cv2
import numpy as np

TESS = r"C:\Program Files\Tesseract-OCR\tesseract.exe"

def grab(video, t, tmpdir):
    p = os.path.join(tmpdir, f"kr_{t:08.2f}.png")
    subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", video,
                    "-frames:v", "1", "-y", p], check=True)
    return cv2.imread(p)

def ocr_digits(img):
    p = tempfile.mktemp(suffix=".png")
    cv2.imwrite(p, img)
    r = subprocess.run([TESS, p, "stdout", "--psm", "6"], capture_output=True, text=True)
    os.remove(p)
    s = "".join(ch for ch in r.stdout if ch.isdigit())
    return int(s) if s else None

def ocr_text(img):
    p = tempfile.mktemp(suffix=".png")
    cv2.imwrite(p, img)
    r = subprocess.run([TESS, p, "stdout", "--psm", "7"], capture_output=True, text=True)
    os.remove(p)
    return r.stdout.strip().upper()

def _runs(row, minlen):
    out, run, s = [], 0, 0
    for x, v in enumerate(row):
        if v:
            if run == 0:
                s = x
            run += 1
        else:
            if run >= minlen:
                out.append((s, s + run))
            run = 0
    if run >= minlen:
        out.append((s, s + run))
    return out

def toi_kills(frame):
    """Neo = HÀNG chứa ≥5 vạch ĐỎ (11 người kia) → vạch TEAL cùng hàng = slot Phát
    (calib mắt t103 @90/330 — chỉ dò màu teal trơn thì ruột-portrait/đồng-hồ lẫn vào).
    Số kill = chữ trắng cố định x0+40..x0+80 (x0 = mép trái vạch, thẳng hàng portrait).
    OCR --psm 6 (psm 7 câm trên chip này — đo thật)."""
    strip = frame[55:100, 400:1520]
    hsv = cv2.cvtColor(strip, cv2.COLOR_BGR2HSV)
    red = (((hsv[:, :, 0] < 10) | (hsv[:, :, 0] > 168)) &
           (hsv[:, :, 1] > 90) & (hsv[:, :, 2] > 90)).astype(np.uint8)
    teal = ((hsv[:, :, 0] > 75) & (hsv[:, :, 0] < 108) &
            (hsv[:, :, 1] > 60) & (hsv[:, :, 2] > 90)).astype(np.uint8)
    cands = [(len(rr), y) for y in range(strip.shape[0])
             for rr in [_runs(red[y], 25)] if len(rr) >= 5]
    for _, y in sorted(cands, reverse=True):
        tt = [(a, b) for a, b in _runs(teal[y], 25)
              if 30 <= b - a <= 80 and not (450 <= a <= 650)]  # 30-80px = bề portrait; loại vùng đồng-hồ (abs 850-1050)
        if tt:
            a, b = max(tt, key=lambda r: r[1] - r[0])
            x0 = a + 400
            roi = frame[24:62, x0 + 40:x0 + 80]
            g = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
            g = cv2.resize(g, None, fx=6, fy=6, interpolation=cv2.INTER_CUBIC)
            _, g = cv2.threshold(g, 175, 255, cv2.THRESH_BINARY_INV)
            g = cv2.copyMakeBorder(g, 30, 30, 30, 30, cv2.BORDER_CONSTANT, value=255)
            return ocr_digits(g), (x0, x0 + 80)
    return None, None

def scan_banners(video, out_rows, step=0.5, white_min=900):
    cap = cv2.VideoCapture(video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 60.0
    stride = max(1, int(round(fps * step)))
    events, last_t, i = [], -9.0, 0
    while True:
        ok = cap.grab()
        if not ok:
            break
        if i % stride == 0:
            ok, fr = cap.retrieve()
            if ok:
                t = i / fps
                roi = fr[985:1032, 770:1150]
                g = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
                nwhite = int((g > 200).sum())
                if nwhite >= white_min:  # pre-filter: banner = nhiều chữ trắng
                    txt = ocr_text(cv2.resize(g, None, fx=3, fy=3))
                    if "KILL" in txt:
                        if t - last_t >= 2.0:  # banner sống ~1.5-2s → dedupe
                            events.append((round(t, 2), txt))
                        last_t = t
        i += 1
    cap.release()
    for t, txt in events:
        out_rows.append({"t": t, "kênh": "banner", "đọc": txt})
    return events

def refine_banner(video, t, tmpdir, white_min=900, max_back=1.2):
    """Mốc banner từ scan 2fps = THÔ (±0.5s, ghi ở frame ĐẦU vượt filter). Tinh chỉnh:
    ffmpeg -ss lùi 0.1s/bước quanh mốc (cùng ROI + pre-filter pixel-trắng kênh B) tới khi
    banner TẮT → onset ±0.1s. max_back chặn misread-OCR kéo run dài."""
    def hit(tt):
        fr = grab(video, tt, tmpdir)
        if fr is None:
            return False
        g = cv2.cvtColor(fr[985:1032, 770:1150], cv2.COLOR_BGR2GRAY)
        return int((g > 200).sum()) >= white_min
    if not hit(t):
        return t, False  # decode ffmpeg lệch grab() cv2 — giữ mốc thô
    tt = t
    while tt - 0.1 >= 0 and t - (tt - 0.1) <= max_back and hit(round(tt - 0.1, 2)):
        tt = round(tt - 0.1, 2)
    # capped = walk-back đụng trần max_back mà banner VẪN sáng → onset chưa chạm đáy,
    # nghi đè lên đuôi banner kill TRƯỚC (multi-kill sát nhau) — mốc KÉM TIN (t106: 155.3/197.8)
    capped = (t - tt >= max_back - 0.05) and hit(round(tt - 0.1, 2))
    return tt, capped

def emit_kills(video, km, ev, out):
    """kills_full = union(km, banner-event tinh-chỉnh chưa có trong km ±0.6s).
    Ghi out (mỗi dòng 1 mốc, format ăn thẳng guardian_duel --killtimes) + <out>_src.csv
    (src: km / banner / banner_capped=onset đụng trần walk-back, kém tin — audit mắt).
    ADDITIVE — output cũ (--out csv, stdout recall) không đổi.
    ⚠ trần đã biết: banner multi-kill <2s bị dedupe kênh B nuốt → union vẫn SÓT các kill đó
    (t106: đủ 24/24 theo ĐẾM nhưng ~3 miss-trước-150s bù ~3 dup-sau; xem W_G_kills_full.md)."""
    extras = []
    with tempfile.TemporaryDirectory() as td:
        for t, _ in ev:
            tr, capped = refine_banner(video, t, td)
            add = min((abs(tr - x) for x in km), default=9e9) > 0.6
            tag = "[THÊM, CAPPED!]" if add and capped else ("[THÊM]" if add else "[≈km, bỏ]")
            print(f"  banner {t:6.1f} → refined {tr:6.2f}  {tag}")
            if add:
                extras.append((round(tr, 2), "banner_capped" if capped else "banner"))
    full = sorted([(x, "km") for x in km] + extras)
    with open(out, "w") as f:
        f.write("\n".join(f"{x:.2f}" for x, _ in full) + "\n")
    src = os.path.splitext(out)[0] + "_src.csv"
    with open(src, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["t", "src"])
        w.writerows((f"{x:.2f}", s) for x, s in full)
    print(f"[emit-kills] km {len(km)} + banner-thêm {len(extras)} = {len(full)} → {out} (+{os.path.basename(src)})")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True)
    ap.add_argument("--times", default="", help="mốc giây phẩy-cách cho kênh leaderboard")
    ap.add_argument("--km", default=None, help="kills.txt/km để so recall")
    ap.add_argument("--banners", action="store_true", help="kênh B: quét banner KILL @2fps")
    ap.add_argument("--emit-kills", dest="emit_kills", default=None,
                    help="ghi kills_full.txt = union(km, banner tinh-chỉnh ±0.1s); cần --banners + --km")
    ap.add_argument("--out", default=None, help="csv kết quả")
    args = ap.parse_args()
    if args.emit_kills and not args.banners:
        sys.exit("--emit-kills cần --banners")

    km = sorted(float(x) for x in open(args.km).read().split()) if args.km else []
    rows = []
    if args.times:
        reads = []
        with tempfile.TemporaryDirectory() as td:
            for t in (float(x) for x in args.times.split(",")):
                fr = grab(args.video, t, td)
                k, span = (None, None) if fr is None else toi_kills(fr)
                kmn = sum(1 for x in km if x <= t)
                rows.append({"t": t, "kênh": "leaderboard", "đọc": k, "km≤t": kmn})
                if k is not None:
                    reads.append((t, k, kmn))
                print(f"t={t:7.1f}  leaderboard-Tôi={k}  km≤t={kmn}")
        # kill-count không giảm theo t → giữ dãy con không-giảm dài nhất, loại misread
        best = []
        for i in range(len(reads)):
            seq = [reads[i]]
            for j in range(i + 1, len(reads)):
                if reads[j][1] >= seq[-1][1]:
                    seq.append(reads[j])
            if len(seq) > len(best):
                best = seq
        if best:
            print(f"[monotonic-clean] {len(best)}/{len(reads)} read giữ: " +
                  " ".join(f"{t:.0f}s={k}" for t, k, _ in best))
            t, k, kmn = best[-1]
            if km and k:
                print(f"[recall km] tại t={t:.0f}: leaderboard={k} vs km≤t={kmn} → km sót ~{(k - kmn) / k * 100:.0f}%")
    if args.banners:
        ev = scan_banners(args.video, rows)
        print(f"banner-KILL events: {len(ev)} (km={len(km)})")
        if km:
            extra = [t for t, _ in ev if min((abs(t - x) for x in km), default=9) > 2.5]
            print(f"  banner-có/km-KHÔNG (±2.5s): {len(extra)} → {[round(t,1) for t in extra][:15]}")
        if args.emit_kills:
            emit_kills(args.video, km, ev, args.emit_kills)
    if args.out:
        with open(args.out, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=sorted({k for r in rows for k in r}))
            w.writeheader(); w.writerows(rows)
        print("->", args.out)

if __name__ == "__main__":
    main()
