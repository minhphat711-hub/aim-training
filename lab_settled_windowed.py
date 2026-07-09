#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Per-RUN settled-fire MOUSE-native cho MOT csv nhieu run (buoi AimLab 1 bang).
Dinh nghia settled = pre60ms_path < 250 counts — IMPORT tu lab_settled.py (1 nguon su that,
§2.6 UPGRADE_AUDIT). Y HET fire_consistency / weapon_split / lab_settled.
Windowing per-run bang [t0,t1] video (mouse offset~0). Cross-check click-cluster.

Promote 07-06 tu outputs/lab_0703/lab_settled_windowed.py (doer 07-03) -> tools/ + bo copy hang-so.

Usage:
  python lab_settled_windowed.py --csv 1.csv --win NAME:t0:t1 [--win ...]
"""
import argparse, bisect, json, os, sys, statistics

# read_csv @ skills/fight-zones/scripts (hard-coupled) — env → repo-rel → hardcode (cung pattern lab_settled)
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)  # de import lab_settled (cung tools/) bat ke cwd
for _d in [os.environ.get("AIM_TOOLS"),
           os.path.join(os.path.dirname(_HERE), "skills", "fight-zones", "scripts"),
           r"D:\AIM\skills\fight-zones\scripts"]:
    if _d and os.path.isfile(os.path.join(_d, "read_csv.py")):
        sys.path.insert(0, _d); break
import read_csv as R
from lab_settled import wilson, SETTLE_WIN_MS, SETTLE_THR_COUNTS  # 1 nguon: settle-def + wilson


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", required=True)
    ap.add_argument("--win", action="append", required=True, help="NAME:t0:t1 in seconds (video~mouse)")
    ap.add_argument("--settle-win", type=float, default=SETTLE_WIN_MS, help="ms window before click")
    ap.add_argument("--settle-thr", type=float, default=SETTLE_THR_COUNTS, help="counts path threshold")
    ap.add_argument("--pad", type=float, default=6.0, help="s pad each side of window to catch full click-cluster")
    a = ap.parse_args()

    cpi, samples = R.load(a.csv)   # (t_ms, dx, dy, fl)
    edges = R.left_down_edges(samples)  # ms, ALL left-down in file
    ts = [s[0] for s in samples]
    edges_s = [e / 1000.0 for e in edges]

    print(f"# csv={os.path.basename(a.csv)} cpi={cpi} total_samples={len(samples)} total_leftdown={len(edges)} span_s={ts[-1]/1000.0:.1f}")
    print(f"# settle def: pre{a.settle_win:.0f}ms path<{a.settle_thr:.0f} counts (mouse-native = fire_consistency/lab_settled)")
    results = []
    for w in a.win:
        name, t0, t1 = w.split(":")
        t0 = float(t0); t1 = float(t1)
        # clicks strictly in [t0,t1] (scoring window)
        win_edges = [e for e in edges if t0 * 1000.0 <= e <= t1 * 1000.0]
        # padded (to see warmup spill)
        pad_edges = [e for e in edges if (t0 - a.pad) * 1000.0 <= e <= (t1 + a.pad) * 1000.0]
        k = 0
        speeds = []; cad = []
        pre = None
        settled_flags = []
        for tm in win_edges:
            i1 = bisect.bisect_right(ts, tm)
            i0 = bisect.bisect_left(ts, tm - a.settle_win)
            path = sum(abs(samples[i][1]) + abs(samples[i][2]) for i in range(i0, i1))
            is_settled = int(path < a.settle_thr)
            k += is_settled
            settled_flags.append(is_settled)
            # hand-speed@click: counts moved in 60ms window / 0.06s -> counts/s; convert in/s via cpi
            speeds.append(path)  # counts in 60ms
            if pre is not None:
                cad.append(tm - pre)
            pre = tm
        n = len(win_edges)
        pct, lo, hi = wilson(k, n)
        # hand-speed median (counts in 60ms -> counts/s -> in/s)
        sp_cps = sorted(speeds)
        med_cps = (statistics.median(speeds) / 0.06) if speeds else 0.0  # counts/s
        med_ins = med_cps / cpi if cpi else 0.0
        p90_cps = (sorted(speeds)[int(0.9 * len(speeds))] / 0.06) if speeds else 0.0
        med_cad = statistics.median(cad) if cad else 0.0
        res = {"name": name, "win": [t0, t1], "n_click_inwin": n, "n_click_pad": len(pad_edges),
               "settled": k, "settled_pct": round(100 * pct, 1),
               "ci95": [round(100 * lo, 1), round(100 * hi, 1)],
               "handspeed_median_cps": round(med_cps, 0), "handspeed_median_ins": round(med_ins, 3),
               "handspeed_p90_cps": round(p90_cps, 0), "cadence_median_ms": round(med_cad, 1)}
        results.append(res)
        print(f"\n== {name}  win[{t0:.0f},{t1:.0f}]s  pad±{a.pad:.0f}s ==")
        print(f"   clicks in-window = {n}   (padded cluster = {len(pad_edges)})")
        print(f"   SETTLED-FIRE mouse = {k}/{n} = {res['settled_pct']}%  CI95 {res['ci95']}")
        print(f"   handspeed@click median = {res['handspeed_median_cps']:.0f} cps / {res['handspeed_median_ins']:.3f} in/s   p90 = {res['handspeed_p90_cps']:.0f} cps")
        print(f"   cadence median = {res['cadence_median_ms']:.1f} ms")
    print("\nJSON:")
    print(json.dumps(results, ensure_ascii=False))


if __name__ == "__main__":
    main()
