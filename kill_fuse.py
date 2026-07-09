#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
kill_fuse.py — HỢP NHẤT 3 nguồn giờ-kill, TIN khi ≥2 nguồn khớp (PENDING V3, Phát 07-09).

TOOL BÁO CÁO THI cho MẮT — KHÔNG thay km làm canonical, KHÔNG sửa gì downstream.
Chỉ xuất bảng thi + json để cổng doer/judge chấm "consensus có thay được km-đơn không".

BA NGUỒN + KIỂU LỆCH RIÊNG (không tương quan lỗi → consensus có giá trị):
  1. KILLMARK (kills_full.txt: km + banner-scan) — dò dấu HUD: lệch frame, banner-cap.
  2. TRACK-END (tracks.jsonl: mốc track kết thúc) — CHỈ track ≥min-obs & interp<max-interp
     (loại track rác đứt lung tung).
     ⚠ TRACK-END ĐỨNG MỘT MÌNH = ĐỒNG HỒ ĐIẾC: track đứt vì địch KHUẤT TƯỜNG / DẠT KHUNG /
        DETECTOR RỚT — KHÔNG chỉ vì chết. CẤM dùng đơn lẻ làm neo hay refiner. Chỉ có giá trị
        khi ≥1 nguồn khác đồng thuận (lệnh Phát 07-09: "đổi đồng-hồ-lệch lấy đồng-hồ-điếc").
  3. CLICK (shot_classifier.json COMBAT labels = click sống, đã lọc dead-windows, đã +offset về
     video-time) — ứng viên "click cuối/gần nhất trước khoảnh khắc kill".

GHÉP CỤM (single-linkage trên anchor km∪track-end; click là nguồn ĐỐI-CHỨNG, không seed cụm để
tránh click dày làm nhoè cụm):
  - Chuỗi km+track-end có gap ≤ tol → 1 cụm.
  - Gắn 1 click sống gần nhất trong ±tol của bất-kỳ thành-viên cụm (mỗi click gắn ≤1 cụm).
  - n_sources = (#nguồn-anchor riêng) + (1 nếu có click). t_fused = median các nguồn khớp.
  - TIN = cụm n_sources ≥ 2. Cụm 1-nguồn = "orphan" (in riêng).

Không phụ thuộc offset ngoài: kills_full/tracks/shot_classifier ĐỀU đã ở video-time
(shot_classifier.t_video = t_mouse + offset_refined). Tool KHÔNG tự tính offset.
"""
import argparse
import csv
import glob
import json
import os
import statistics
import sys


# ---------- nạp 3 nguồn ----------
def load_km(run_dir):
    """kills_full.txt → [(t, src)]  (src = 'km'/'banner' từ kills_full_src.csv nếu có)."""
    path = os.path.join(run_dir, "kills_full.txt")
    if not os.path.isfile(path):
        sys.exit("[FATAL] không thấy kills_full.txt trong run-dir: %s" % run_dir)
    times = [float(x) for x in open(path, encoding="utf-8") if x.strip()]
    srcmap = {}
    scsv = os.path.join(run_dir, "kills_full_src.csv")
    if os.path.isfile(scsv):
        for row in csv.DictReader(open(scsv, encoding="utf-8")):
            try:
                srcmap[round(float(row["t"]), 2)] = row.get("src", "")
            except (ValueError, KeyError):
                pass
    return [(t, srcmap.get(round(t, 2), "km")) for t in sorted(times)]


def load_trackends(run_dir, min_obs, max_interp):
    """tracks*.jsonl → [track-end t] cho track ≥min_obs obs & interp-frac<max_interp."""
    cands = glob.glob(os.path.join(run_dir, "tracks*.jsonl"))
    if not cands:
        sys.exit("[FATAL] không thấy tracks*.jsonl trong run-dir: %s" % run_dir)
    path = cands[0]
    obs_by_track = {}
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        o = json.loads(line)
        if "track_id" not in o:  # bỏ dòng trailer __DONE__
            continue
        obs_by_track.setdefault(o["track_id"], []).append(o)
    ends = []
    n_tracks = len(obs_by_track)
    for obs in obs_by_track.values():
        n = len(obs)
        if n < min_obs:
            continue
        frac = sum(1 for o in obs if o.get("interpolated")) / n
        if frac >= max_interp:
            continue
        ends.append(max(o["t"] for o in obs))
    return sorted(ends), n_tracks, os.path.basename(path)


def load_clicks(run_dir):
    """shot_classifier.json COMBAT labels → [t_video] (click sống, dead-filtered)."""
    path = os.path.join(run_dir, "shot_classifier.json")
    if not os.path.isfile(path):
        sys.exit("[FATAL] không thấy shot_classifier.json (nguồn click sống dead-filtered) "
                 "trong run-dir: %s\n  (fallback mouse-csv thô chưa build — thêm khi tape thiếu file này)" % run_dir)
    sc = json.load(open(path, encoding="utf-8"))
    clicks = [l["t_video"] for l in sc.get("labels", []) if l.get("label") == "COMBAT"]
    off = sc.get("summary", {}).get("offset_video_minus_mouse_s")
    return sorted(clicks), off


# ---------- ghép cụm ----------
def fuse(km, trackends, clicks, tol):
    """
    km: [(t,src)]  ·  trackends: [t]  ·  clicks: [t]  ·  tol: giây.
    → list cụm, mỗi cụm dict {km_times, km_srcs, te_times, click, n_sources, t_fused}.
    """
    anchors = sorted([(t, "km", s) for t, s in km] + [(t, "te", None) for t in trackends])
    clusters = []
    if anchors:
        cur = [anchors[0]]
        for a in anchors[1:]:
            if a[0] - cur[-1][0] <= tol:
                cur.append(a)
            else:
                clusters.append(cur)
                cur = [a]
        clusters.append(cur)

    used = set()  # click index đã gán → mỗi click ≤1 cụm
    out = []
    for c in clusters:
        km_times = [t for t, s, _ in c if s == "km"]
        km_srcs = [x for t, s, x in c if s == "km"]
        te_times = [t for t, s, _ in c if s == "te"]
        members = [t for t, _, _ in c]
        # click gần nhất chưa dùng, trong tol của bất-kỳ thành-viên
        best_i, best_d = None, None
        for i, cl in enumerate(clicks):
            if i in used:
                continue
            d = min(abs(cl - m) for m in members)
            if d <= tol and (best_d is None or d < best_d):
                best_i, best_d = i, d
        click = None
        if best_i is not None:
            used.add(best_i)
            click = clicks[best_i]

        n_anchor_src = (1 if km_times else 0) + (1 if te_times else 0)
        n_sources = n_anchor_src + (1 if click is not None else 0)
        reps = []
        if km_times:
            reps.append(statistics.median(km_times))
        if te_times:
            reps.append(statistics.median(te_times))
        if click is not None:
            reps.append(click)
        out.append({
            "km_times": km_times, "km_srcs": km_srcs,
            "te": statistics.median(te_times) if te_times else None,
            "click": click,
            "n_sources": n_sources,
            "t_fused": statistics.median(reps),
        })
    return out


# ---------- báo cáo ----------
def build_report(tape, run_dir, tol, min_obs, max_interp,
                 km, trackends, n_tracks, tr_file, clicks, off,
                 leaderboard=None):
    clusters = fuse(km, trackends, clicks, tol)
    trusted = [c for c in clusters if c["n_sources"] >= 2]
    orphan = [c for c in clusters if c["n_sources"] < 2]
    km_clusters = [c for c in clusters if c["km_times"]]
    trusted_km = [c for c in trusted if c["km_times"]]
    trusted_no_km = [c for c in trusted if not c["km_times"]]
    orphan_km = [c for c in orphan if c["km_times"]]  # km n_sources==1

    # |t_fused - t_km| trên cụm-tin có km
    devs = [abs(c["t_fused"] - statistics.median(c["km_times"])) for c in trusted_km]

    # per-km exam rows (canonical loop): mỗi km → cụm chứa nó
    km2cluster = {}
    for c in km_clusters:
        for t in c["km_times"]:
            km2cluster[round(t, 3)] = c
    kills_rows = []
    for t, src in km:
        c = km2cluster[round(t, 3)]
        kills_rows.append({
            "t_km": round(t, 2), "km_src": src,
            "t_trackend": round(c["te"], 2) if c["te"] is not None else None,
            "t_click": round(c["click"], 2) if c["click"] is not None else None,
            "t_fused": round(c["t_fused"], 2),
            "n_sources": c["n_sources"],
            "dev_km": round(abs(c["t_fused"] - t), 3),
        })

    # contested: km-orphan | |dev|>0.2 | trusted-no-km
    contested = []
    for r in kills_rows:
        if r["n_sources"] < 2:
            contested.append({"kind": "km-orphan", "t": r["t_km"], "km_src": r["km_src"],
                              "n_sources": 1, "note": "km một mình — không track-end/click khớp"})
        elif r["dev_km"] > 0.2:
            contested.append({"kind": "dev>0.2", "t": r["t_km"], "t_fused": r["t_fused"],
                              "dev_km": r["dev_km"], "n_sources": r["n_sources"],
                              "note": "t_fused lệch t_km >0.2s"})
    for c in trusted_no_km:
        contested.append({"kind": "trusted-no-km", "t_fused": round(c["t_fused"], 2),
                          "t_trackend": round(c["te"], 2) if c["te"] is not None else None,
                          "t_click": round(c["click"], 2) if c["click"] is not None else None,
                          "n_sources": c["n_sources"],
                          "note": "cụm-tin ≥2 nguồn NHƯNG không có km (kill km sót HOẶC track-điếc+click trùng)"})

    return {
        "tape": tape, "run_dir": run_dir, "tol": tol,
        "min_obs": min_obs, "max_interp": max_interp,
        "offset_video_minus_mouse_s": off,
        "n_km": len(km), "n_trackend_qual": len(trackends), "n_tracks_total": n_tracks,
        "tracks_file": tr_file, "n_clicks_combat": len(clicks),
        "leaderboard_count": leaderboard,
        "n_clusters": len(clusters), "n_trusted": len(trusted), "n_orphan": len(orphan),
        "trusted_with_km": len(trusted_km), "trusted_no_km": len(trusted_no_km),
        "km_orphan": len(orphan_km),
        "dev_km_median": round(statistics.median(devs), 3) if devs else None,
        "dev_km_max": round(max(devs), 3) if devs else None,
        "kills": kills_rows,
        "trusted_no_km_list": [
            {"t_fused": round(c["t_fused"], 2),
             "t_trackend": round(c["te"], 2) if c["te"] is not None else None,
             "t_click": round(c["click"], 2) if c["click"] is not None else None,
             "n_sources": c["n_sources"]} for c in trusted_no_km],
        "contested": contested,
    }


def print_report(rep):
    p = print
    p("=" * 78)
    p("KILL_FUSE — %s   (tol=%.2fs · offset=%s · track qual ≥%d obs & interp<%.0f%%)"
      % (rep["tape"], rep["tol"], rep["offset_video_minus_mouse_s"],
         rep["min_obs"], rep["max_interp"] * 100))
    p("=" * 78)
    lb = rep["leaderboard_count"] if rep["leaderboard_count"] is not None else "n/a"
    p("NGUỒN: km(kills_full)=%d · track-end-qual=%d/%d · click-COMBAT=%d"
      % (rep["n_km"], rep["n_trackend_qual"], rep["n_tracks_total"], rep["n_clicks_combat"]))
    p("(a) km-canonical=%d  vs  cụm-TIN(≥2 nguồn)=%d  vs  leaderboard=%s"
      % (rep["n_km"], rep["n_trusted"], lb))
    p("    trusted-với-km=%d · trusted-KHÔNG-km=%d · km-orphan=%d · orphan-tổng=%d"
      % (rep["trusted_with_km"], rep["trusted_no_km"], rep["km_orphan"], rep["n_orphan"]))
    p("(b) trong cụm-tin có km: |t_fused−t_km| median=%s max=%s"
      % (rep["dev_km_median"], rep["dev_km_max"]))
    p("-" * 78)
    p("BẢNG THI per-kill (canonical loop trên km):")
    p("  %-9s %-8s %-10s %-9s %-9s %-3s %s"
      % ("t_km", "src", "t_trkend", "t_click", "t_fused", "N", "dev_km"))
    for r in rep["kills"]:
        flag = ""
        if r["n_sources"] < 2:
            flag = "  ← km-ORPHAN"
        elif r["dev_km"] > 0.2:
            flag = "  ← dev>0.2"
        p("  %-9.2f %-8s %-10s %-9s %-9.2f %-3d %.3f%s"
          % (r["t_km"], r["km_src"],
             ("-" if r["t_trackend"] is None else "%.2f" % r["t_trackend"]),
             ("-" if r["t_click"] is None else "%.2f" % r["t_click"]),
             r["t_fused"], r["n_sources"], r["dev_km"], flag))
    if rep["trusted_no_km_list"]:
        p("-" * 78)
        p("CỤM-TIN KHÔNG-KM (≥2 nguồn, km sót HOẶC track-điếc+click trùng — CẦN MẮT):")
        p("  %-9s %-10s %-9s %-3s" % ("t_fused", "t_trkend", "t_click", "N"))
        for c in rep["trusted_no_km_list"]:
            p("  %-9.2f %-10s %-9s %-3d"
              % (c["t_fused"],
                 ("-" if c["t_trackend"] is None else "%.2f" % c["t_trackend"]),
                 ("-" if c["t_click"] is None else "%.2f" % c["t_click"]),
                 c["n_sources"]))
    p("-" * 78)
    p("CONTESTED (%d): km-orphan + |dev|>0.2 + trusted-no-km" % len(rep["contested"]))
    for c in rep["contested"]:
        t = c.get("t", c.get("t_fused"))
        p("  [%s] t≈%.2f  %s" % (c["kind"], t, c["note"]))
    p("=" * 78)


# ---------- selftest ----------
def selftest():
    """Synthetic: 3 kill events + 1 deaf track-end + 1 lonely km. Assert cụm/orphan đúng."""
    # event A@10: km 10.0 + te 10.2 + click 9.85  → 3 nguồn TIN
    # event B@20: km 20.0 + click 19.9 (no te)     → 2 nguồn TIN
    # event C@30: km 30.0 một mình                 → km-ORPHAN
    # deaf D@40: te 40.0 + click 39.95 (no km)     → 2 nguồn TIN, no-km (đồng-hồ-điếc trùng click)
    # lonely te E@50: te 50.0 một mình             → orphan (te), KHÔNG vào contested
    km = [(10.0, "km"), (20.0, "km"), (30.0, "km")]
    te = [10.2, 40.0, 50.0]
    clicks = [9.85, 19.9, 39.95, 25.0]  # 25.0 = click lạc không gần cụm nào
    rep = build_report("SELFTEST", ".", 0.25, 30, 0.20, km, te, 3, "x", clicks, -2.0)
    assert rep["n_km"] == 3, rep["n_km"]
    assert rep["trusted_with_km"] == 2, rep["trusted_with_km"]        # A, B
    assert rep["trusted_no_km"] == 1, rep["trusted_no_km"]            # D
    assert rep["km_orphan"] == 1, rep["km_orphan"]                    # C
    kinds = sorted(c["kind"] for c in rep["contested"])
    assert kinds == ["km-orphan", "trusted-no-km"], kinds
    # click lạc 25.0 KHÔNG bị gán (không thành nguồn)
    rowB = [r for r in rep["kills"] if r["t_km"] == 20.0][0]
    assert rowB["t_click"] == 19.9 and rowB["n_sources"] == 2, rowB
    # 3-nguồn A: t_fused = median(10.0,10.2,9.85)=10.0
    rowA = [r for r in rep["kills"] if r["t_km"] == 10.0][0]
    assert rowA["n_sources"] == 3 and abs(rowA["t_fused"] - 10.0) < 1e-9, rowA
    print("[selftest] OK — cụm/orphan/contested + t_fused logic đúng.")


def main():
    ap = argparse.ArgumentParser(description="Hợp nhất 3 nguồn giờ-kill, tin khi ≥2 khớp (V3).")
    ap.add_argument("--run-dir", help="thư mục chứa kills_full.txt + tracks*.jsonl + shot_classifier.json")
    ap.add_argument("--tape", default="?", help="nhãn tape cho output")
    ap.add_argument("--tol", type=float, default=0.15, help="cửa dung sai giây (mặc định 0.15; thử 0.25)")
    ap.add_argument("--min-obs", type=int, default=30, help="track qualify: ≥ obs")
    ap.add_argument("--max-interp", type=float, default=0.20, help="track qualify: interp-frac <")
    ap.add_argument("--leaderboard", type=int, default=None, help="leaderboard-count (tra DATA) cho bảng thi")
    ap.add_argument("--out", default=None, help="đường dẫn json ra (mặc định <run-dir>/kill_fuse.json)")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()

    if args.selftest:
        selftest()
        return
    if not args.run_dir:
        ap.error("cần --run-dir (hoặc --selftest)")

    km = load_km(args.run_dir)
    trackends, n_tracks, tr_file = load_trackends(args.run_dir, args.min_obs, args.max_interp)
    clicks, off = load_clicks(args.run_dir)
    rep = build_report(args.tape, args.run_dir, args.tol, args.min_obs, args.max_interp,
                       km, trackends, n_tracks, tr_file, clicks, off, args.leaderboard)
    print_report(rep)
    out = args.out or os.path.join(args.run_dir, "kill_fuse.json")
    json.dump(rep, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("\n[json] %s" % out)


if __name__ == "__main__":
    main()
