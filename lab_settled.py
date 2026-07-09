#!/usr/bin/env python3
"""lab_settled.py — settled-fire% MOUSE-NATIVE cho file MouseTester AimLab (so duoc voi DM/ranked).

Vi sao: do "warm-up co chuyen hoa khong" can CUNG cay thuoc hai dau. settled_fire_engine (avro)
= 90-100% tren lab-click, CAM so voi settled-fire mouse (~20-40%) — CLAUDE.md. Tool nay tinh
settled-fire tu CHINH file chuot lab (pre60_path<250, y het fire_consistency/weapon_split)
-> so thang duoc voi ranked/DM cung dem.

Vi du:
  & python lab_settled.py --csv "D:\\AIM\\VOD aimlabs\\*.csv" [--out <dir>]
  & python lab_settled.py --csv aimlabs1.csv --engine-shots shot60_shots.csv   # +so IN-RUN (Option A 07-06)
Output: bang per-file (thu tu mtime = thu tu tap trong toi) + JSON stdout.
~~Caveat: click lab lan vai click UI menu giua run (~1-3/file) — nhieu nho, ghi chu, khong loc.~~
→ ĐO THẬT 07-06 (PENDING đã duyệt Option A): click menu KHÔNG nhỏ — 27/118 (23%), settled 100%
  → thổi +12pp (59.3%→47.3% in-run). Có avro cùng run → LUÔN truyền --engine-shots để có số in-run;
  số `pct` legacy giữ in để so lịch-sử, ĐỪNG pool lẫn hai mẫu-số (tiền lệ fsk).
"""
import argparse, glob, json, math, os, sys

# ★ MỘT NGUỒN SỰ THẬT cho định-nghĩa settled-fire mouse-native (§2.6 UPGRADE_AUDIT, chốt 07-06):
# pre-{SETTLE_WIN}ms path < {SETTLE_THR} counts. lab_settled_windowed.py IMPORT 2 hằng này (khỏi copy).
# fire_consistency / weapon_split cùng định-nghĩa — nếu đổi, đổi ở đây rồi wire nơi khác.
SETTLE_WIN_MS = 60.0
SETTLE_THR_COUNTS = 250.0


def wilson(k, n):
    if n == 0:
        return (0.0, 0.0, 1.0)
    z = 1.959964; p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (p, max(0.0, c - h), min(1.0, c + h))


def _nearest_abs(sorted_arr, v):
    import bisect
    i = bisect.bisect_left(sorted_arr, v)
    best = float("inf")
    for j in (i - 1, i):
        if 0 <= j < len(sorted_arr):
            best = min(best, abs(sorted_arr[j] - v))
    return best


def engine_match(edges_ms, shots_s, tol_ms=35.0):
    """Quét offset click-train ↔ shot-train engine (mouse_ms = shot_s*1000 + off_ms).
    Trả (off_ms, matched_mask theo thứ tự edges đã sort). tol 35ms vì shot t_s bám tick engine
    ~60Hz (grain 16.7ms, jitter |dt| med ~18ms đo 07-06) — đặc-hiệu nằm ở TRAIN, không ở tol chặt."""
    shots_ms = sorted(s * 1000.0 for s in shots_s)
    edges = sorted(edges_ms)
    if not edges or not shots_ms:
        return None, []
    lo = edges[0] - shots_ms[-1] - 5000
    hi = edges[-1] - shots_ms[0] + 5000

    def score(off):
        return sum(_nearest_abs(edges, s + off) <= tol_ms for s in shots_ms)
    best_off, best_sc = None, -1
    off = lo
    while off <= hi:
        sc = score(off)
        if sc > best_sc: best_sc, best_off = sc, off
        off += 5.0
    center, best_sc = best_off, -1
    off = center - 50.0
    while off <= center + 50.0:
        sc = score(off)
        if sc > best_sc: best_sc, best_off = sc, off
        off += 1.0
    shifted = [s + best_off for s in shots_ms]
    mask = [_nearest_abs(shifted, e) <= tol_ms for e in edges]
    return best_off, mask


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", required=True, help="glob file MouseTester lab")
    ap.add_argument("--settle-win", type=float, default=SETTLE_WIN_MS)
    ap.add_argument("--settle-thr", type=float, default=SETTLE_THR_COUNTS)
    ap.add_argument("--engine-shots", default=None,
                    help="shot60_shots.csv cùng run → thêm số IN-RUN (lọc click menu, Option A 07-06)")
    a = ap.parse_args()

    # path fight-zones scripts: env → thư-mục repo cạnh file này → hardcode (audit 07-05)
    for d in [os.environ.get("AIM_TOOLS"),
              os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "skills", "fight-zones", "scripts"),
              r"D:\AIM\skills\fight-zones\scripts"]:
        if d and os.path.isfile(os.path.join(d, "read_csv.py")):
            sys.path.insert(0, d); break
    import read_csv as R
    import bisect

    eng_shots = None
    if a.engine_shots:
        import csv as _csv
        eng_shots = [float(r["t_s"]) for r in _csv.DictReader(open(a.engine_shots, newline=""))]

    files = sorted(glob.glob(a.csv), key=os.path.getmtime)
    out = []
    for p in files:
        cpi, samples = R.load(p)
        edges = R.left_down_edges(samples)      # ms; samples = (t, dx, dy, flags), bit0=left
        ts = [s[0] for s in samples]
        holds = []                               # ms giữ LMB: buttonflags = CỜ SỰ KIỆN (1=down-event, 2=up-event), KHÔNG phải trạng thái — pair down->up (fix 07-05, bản state-machine cho 2ms rác)
        t_down = None
        for t, dx, dy, fl in samples:
            if fl & 1:
                t_down = t
            elif fl & 2 and t_down is not None:
                holds.append(t - t_down); t_down = None
        k = 0
        settled_flags = []
        for tm in edges:
            i1 = bisect.bisect_right(ts, tm)
            i0 = bisect.bisect_left(ts, tm - a.settle_win)
            path = sum(abs(samples[i][1]) + abs(samples[i][2]) for i in range(i0, i1))
            settled_flags.append(path < a.settle_thr)
            k += int(path < a.settle_thr)
        n = len(edges)
        pct, lo, hi = wilson(k, n)
        inrun = None
        if eng_shots:
            off_ms, mask = engine_match(sorted(edges), eng_shots)
            if off_ms is not None:
                order = sorted(range(len(edges)), key=lambda i: edges[i])
                k_in = sum(settled_flags[order[i]] for i, m in enumerate(mask) if m)
                n_in = sum(mask)
                pi, li, hi_ = wilson(k_in, n_in)
                match_rate = n_in / len(eng_shots) if eng_shots else 0
                inrun = {"offset_ms": round(off_ms, 1), "match": f"{n_in}/{len(eng_shots)}",
                         "clicks_inrun": n_in, "settled_inrun": k_in,
                         "pct_inrun": round(100 * pi, 1),
                         "ci95_inrun": [round(100 * li, 1), round(100 * hi_, 1)],
                         "flag": "OK" if match_rate >= 0.9 else "WEAK-đọc-chiều (nghi sai cặp csv↔run)"}
        holds.sort()
        def pctl(v, q):
            return round(v[min(len(v) - 1, int(q * len(v)))], 1) if v else None
        import time
        rec = {"file": os.path.basename(p),
               "mtime": time.strftime("%H:%M", time.localtime(os.path.getmtime(p))),
               "clicks": n, "settled": k, "pct": round(100 * pct, 1),
               "ci95": [round(100 * lo, 1), round(100 * hi, 1)],
               "holds": len(holds), "hold_p50": pctl(holds, 0.5), "hold_p90": pctl(holds, 0.9),
               "hold_ge103_pct": (round(100 * sum(h >= 103 for h in holds) / len(holds), 1)
                                  if holds else None)}
        if inrun: rec["inrun"] = inrun
        out.append(rec)
    print(json.dumps({"def": "settled = pre60_path<250 counts (mouse-native, = fire_consistency); "
                             "hold_* = ms giữ LMB (down->up), ge103=hold vượt cycle Vandal 103ms; "
                             "inrun = mẫu-số lọc click-menu qua match engine ±35ms (Option A 07-06 — "
                             "pct legacy vs pct_inrun KHÁC mẫu-số, đừng pool lẫn)",
                      "files": out}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
