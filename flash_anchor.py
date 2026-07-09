# flash_anchor.py — re-anchor offset video↔mouse bằng MUZZLE-FLASH VIÊN-1 (fix gốc PENDING h)
#
# Vấn-đề: offset audio-anchor (fight_zones) bị bias per-tape +0.10..+0.24s tùy match%
# (evidence: outputs/fable_a2z/FLASHBIAS_3TAPE_2026-07-06.md). Bias KHÔNG phải hằng toàn-cục
# → fix duy nhất = re-anchor visual per-tape: chọn K click clean cách-ly, dò muzzle-flash
# ĐẦU TIÊN (đa-đỉnh — max-delta đơn thuần bắt nhầm viên-2 của burst, vụ W21 FRAMELAG_T103),
# bias = t_click_video − t_flash1, offset_refined = offset_audio − median(bias).
#
# Dùng:
#   $env:PYTHONUTF8=1; & "D:\AIM\.venv\Scripts\python.exe" D:\AIM\tools\flash_anchor.py `
#       --video "D:\AIM\vod dm\X.mp4" --offset -2.67 `
#       --bullets "D:\AIM\outputs\dm_run_tXXX\tXXX\audio\bullets.csv" [--out ref.json]
#   (hoặc --mouse <MouseTester csv> khi chưa có bullets.csv)
#   --selftest : chạy t106 + t104, expect bias_median ∈ [0.085, 0.115]
#
# Seek = ffmpeg -ss (CẤM cv2 POS_MSEC — snap keyframe OBS ~8s, luật repo).
import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile

import numpy as np
import cv2

FPS = 120.0  # strip re-render 120fps (nội suy từ VOD; granularity dò flash ~8.3ms)
TOOL_VERSION = "flash_anchor v1.0 (2026-07-06)"


# ── nguồn click ──────────────────────────────────────────────────────────────

def clicks_from_bullets(path):
    """t_down_video của MỌI click (cho cách-ly) + mask click ĐO ĐƯỢC (clean, sống, có đạn)."""
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    ts = [float(r["t_down_video"]) for r in rows]
    ok = [r["flag"] == "clean" and not r["dead_flag"].strip()
          and int(r["n_bullets_audio"] or 0) >= 1 for r in rows]
    return ts, ok


def clicks_from_mouse(path, offset):
    """t_down_video từ MouseTester csv: t_video = t_mouse + offset.

    buttonflags = CỜ SỰ KIỆN (1=down-event, 2=up-event), KHÔNG phải trạng thái giữ
    (luật parse CLAUDE.md 07-06). Sanity: hold_p50 < 20ms = parse sai → abort.
    """
    sys.path.insert(0, r"D:\AIM\skills\fight-zones\scripts")
    from read_csv import load as load_mouse  # parser MouseTester dùng chung toàn repo
    _, samples = load_mouse(path)  # (t_ms, dx, dy, flags) sorted
    downs = [t / 1000.0 for t, _dx, _dy, fl in samples if fl & 1]
    ups = [t / 1000.0 for t, _dx, _dy, fl in samples if fl & 2]
    holds, j = [], 0
    for d in downs:
        while j < len(ups) and ups[j] <= d:
            j += 1
        if j < len(ups):
            holds.append(ups[j] - d)
    if holds and np.median(holds) < 0.020:
        raise SystemExit(f"[FATAL] hold_p50={np.median(holds)*1000:.1f}ms < 20ms = PARSE SAI "
                         "buttonflags (luật CLAUDE.md) — kiểm tra file mouse.")
    ts = [d + offset for d in downs]
    return ts, [True] * len(ts)


def pick_clicks(ts, ok, n, isolate, pre):
    """Click đo được, cách-ly ≥isolate s với MỌI click khác, đủ lề đầu tape; trải đều."""
    picked = []
    for i, t in enumerate(ts):
        if not ok[i] or t < pre + 0.1:
            continue
        near = [abs(t - u) for j, u in enumerate(ts) if j != i]
        if near and min(near) < isolate:
            continue
        picked.append(t)
    if len(picked) <= n:
        return picked
    idx = np.linspace(0, len(picked) - 1, n).round().astype(int)
    return [picked[i] for i in sorted(set(idx))]


# ── dò flash ─────────────────────────────────────────────────────────────────

def grab_strip(video, t0, n_frames, outdir):
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{t0:.4f}", "-i", video,
           "-frames:v", str(n_frames), "-vf", f"fps={FPS:g},scale=640:-1", "-q:v", "3",
           os.path.join(outdir, "f_%03d.jpg")]
    # ponytail: near-EOF seek (positive offset → last click past video end) makes ffmpeg
    # write no packets and exit non-zero. Don't crash the whole run — return whatever frames
    # exist; first_flash's `len(frames) < 4` guard turns an empty/short strip into NO-FLASH.
    subprocess.run(cmd)
    return sorted(os.path.join(outdir, f) for f in os.listdir(outdir) if f.endswith(".jpg"))


def flash_signal(img):
    """Độ sáng 2 ROI: A quanh tâm (flash bừng quanh crosshair) + B họng súng."""
    h, w = img.shape[:2]
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    a = g[int(h * 0.38):int(h * 0.62), int(w * 0.38):int(w * 0.62)].mean()
    b = g[int(h * 0.55):int(h * 0.85), int(w * 0.50):int(w * 0.78)].mean()
    return a, b


def first_flash(video, t_click, pre, post, tmpdir):
    """t_flash1 + số đỉnh. Đa-đỉnh threshold-hoá rồi lấy đỉnh ĐẦU — max-delta đơn thuần
    bắt nhầm viên-2 của burst (đính chính W21, FLASHBIAS memo)."""
    t0 = t_click - pre
    n_frames = int((pre + post) * FPS) + 1
    strip_dir = os.path.join(tmpdir, f"strip_{t_click:.2f}")
    os.makedirs(strip_dir, exist_ok=True)
    frames = grab_strip(video, t0, n_frames, strip_dir)
    if len(frames) < 4:
        return None, 0
    sig = np.array([flash_signal(cv2.imread(p)) for p in frames])  # (n, 2)
    d = np.diff(sig, axis=0)
    comb = d.max(axis=1)  # kênh mạnh nhất per-frame
    med = np.median(np.abs(comb))
    thr = max(4.0 * med, 0.35 * comb.max())
    peaks = [i + 1 for i in range(len(comb))
             if comb[i] >= thr
             and (i == 0 or comb[i] >= comb[i - 1])
             and (i == len(comb) - 1 or comb[i] > comb[i + 1])]
    merged = []  # gộp đỉnh dính nhau (cách <3 frame = cùng một flash)
    for k in peaks:
        if merged and (k - merged[-1]) < 3:
            continue
        merged.append(k)
    if not merged:
        return None, 0
    return t0 + merged[0] / FPS, len(merged)


# ── main ─────────────────────────────────────────────────────────────────────

def git_head():
    try:
        return subprocess.run(["git", "-C", r"D:\AIM", "rev-parse", "--short", "HEAD"],
                              capture_output=True, text=True, timeout=10).stdout.strip() or None
    except Exception:
        return None


def run(video, offset, bullets=None, mouse=None, n=8, isolate=1.0,
        pre=0.30, post=0.15, out=None, quiet=False):
    if bullets:
        ts, ok = clicks_from_bullets(bullets)
    else:
        ts, ok = clicks_from_mouse(mouse, offset)
    clicks = pick_clicks(ts, ok, n, isolate, pre)

    per_click = []
    tmpdir = tempfile.mkdtemp(prefix="flash_anchor_")
    try:
        for t in clicks:
            t_flash, n_flashes = first_flash(video, t, pre, post, tmpdir)
            bias = (t - t_flash) if t_flash is not None else None
            per_click.append({"t_click_video": round(t, 4),
                              "t_flash1": round(t_flash, 4) if t_flash else None,
                              "bias": round(bias, 4) if bias is not None else None,
                              "n_flashes": n_flashes})
            if not quiet:
                fs = f"flash1@{t_flash:8.3f}  bias={bias:+.3f}s  n_flash={n_flashes}" \
                    if t_flash else "NO-FLASH"
                print(f"  click@{t:8.3f}  {fs}")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    biases = np.array([c["bias"] for c in per_click if c["bias"] is not None])
    if len(biases):
        med0 = np.median(biases)
        mad0 = np.median(np.abs(biases - med0))
        core = biases[np.abs(biases - med0) <= max(2 * mad0, 0.5 / FPS)]  # loại outlier >2×MAD
        bias_median = float(np.median(core))
        bias_mad = float(np.median(np.abs(core - bias_median)))
        n_used = int(len(core))
    else:
        bias_median, bias_mad, n_used = None, None, 0

    reliable = n_used >= 4 and bias_mad is not None and bias_mad <= 0.05
    offset_refined = round(offset - bias_median, 4) if bias_median is not None else None
    result = {"offset_audio": offset, "bias_per_click": per_click,
              "bias_median": round(bias_median, 4) if bias_median is not None else None,
              "bias_mad": round(bias_mad, 4) if bias_mad is not None else None,
              "n_used": n_used, "offset_refined": offset_refined,
              "reliable": reliable, "tool_version": TOOL_VERSION, "git_head": git_head()}

    if not reliable:
        print(f"[WARN] n_used={n_used} / MAD lõi={bias_mad} — KHÔNG đủ tin, "
              f"khuyên GIỮ offset_audio={offset}")
    flag = "OK" if reliable else "UNRELIABLE"
    bm = f"{bias_median:+.3f}" if bias_median is not None else "n/a"
    orf = f"{offset_refined:+.4f}" if offset_refined is not None else "n/a"
    sp = f"{bias_mad:.3f}" if bias_mad is not None else "n/a"
    print(f"SYNC-HC: offset_audio={offset:+.4f} flash_bias={bm} "
          f"offset_refined={orf} n={n_used} spread={sp} [{flag}]")

    if out:
        with open(out, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2)
        print(f"[OUT] {out}")
    return result


SELFTEST = [  # (tên, video, bullets, offset_audio) — chuẩn FLASHBIAS_3TAPE: bias ~+0.100
    ("t106", r"D:\AIM\vod dm\2026-07-06 00-26-19.mp4",
     r"D:\AIM\outputs\dm_run_t106\t106\audio\bullets.csv", -2.67),
    ("t104", r"D:\AIM\vod dm\2026-07-06 00-09-43.mp4",
     r"D:\AIM\outputs\dm_run_t104\t104\audio\bullets.csv", -2.941),
]


def selftest():
    ok_all = True
    for name, video, bullets, offset in SELFTEST:
        print(f"== SELFTEST {name} ==")
        r = run(video, offset, bullets=bullets)
        bm = r["bias_median"]
        passed = bm is not None and 0.085 <= bm <= 0.115 and r["reliable"]
        ok_all &= passed
        print(f"{name}: bias_median={bm} expect [0.085,0.115] reliable={r['reliable']} "
              f"→ {'PASS' if passed else 'FAIL'}")
    sys.exit(0 if ok_all else 1)


def main():
    ap = argparse.ArgumentParser(description="Re-anchor offset video↔mouse bằng muzzle-flash viên-1")
    ap.add_argument("--video")
    ap.add_argument("--offset", type=float, help="offset audio-anchor từ fight_zones (video = mouse + offset)")
    ap.add_argument("--bullets", help="bullets.csv (bullet_audio) — ưu tiên; lọc clean/sống/n_bullets≥1")
    ap.add_argument("--mouse", help="MouseTester csv (fallback khi chưa có bullets)")
    ap.add_argument("--n", type=int, default=8)
    ap.add_argument("--isolate", type=float, default=1.0)
    ap.add_argument("--pre", type=float, default=0.30)
    ap.add_argument("--post", type=float, default=0.15)
    ap.add_argument("--out", help="ghi JSON kết quả")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
    if not a.video or a.offset is None or not (a.bullets or a.mouse):
        ap.error("cần --video --offset và một nguồn click (--bullets hoặc --mouse)")
    run(a.video, a.offset, bullets=a.bullets, mouse=a.mouse, n=a.n,
        isolate=a.isolate, pre=a.pre, post=a.post, out=a.out)


if __name__ == "__main__":
    main()
