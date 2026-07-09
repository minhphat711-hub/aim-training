# -*- coding: utf-8 -*-
"""crowd_tag.py — THẺ TAG đám-đông quanh mỗi cái chết (#8, đọc tracks.jsonl, 07-09).

Với MỖI death-window mở tại t0: đếm track địch có obs trong [t0 - lookback, t0]
(pre-death). Xuất tag "solo" (0-1 track) vs "crowd" (>=2 track) để TÁCH QUẦN THỂ.

★ LUẬT TRÓI #8 (phiếu vàng t109): đây là THẺ TAG tách quần thể bày cạnh nhau —
  CẤM dùng làm bộ lọc tự động loại chết khỏi mẫu số aim. Mọi báo cáo phải bày
  CẢ HAI quần thể (solo + crowd). Tool KHÔNG loại gì; chỉ dán nhãn.

⚠ ĐỌC-CHIỀU: track = sản phẩm detector, chỉ chạy TRONG duel-windows (dense_duel
  --windows). Death-window rơi ngoài vùng-detect → 0 track = "solo" GIẢ (chưa
  chắc thật solo, có thể detector không soi ở đó). n_obs_other==0 đọc thận trọng.
  "other" = MỌI track hiện trong cửa (KHÔNG cô-lập được track đang duel) → n gồm
  cả kẻ mình đang bắn; đọc như "mật-độ địch quanh chết", không phải "số kẻ phụ".

Non-death windows (spawn/menu/end-trận) KHÔNG có flag trong death_windows.json →
truyền `--exclude-starts` (t0 phẩy-cách, khớp ±tol); chúng in tag "non_death",
KHÔNG vào tổng solo/crowd. t109: --exclude-starts "0.0,176.65,189.9,328.9".
"""
from __future__ import annotations
import argparse, bisect, json, os


def load_tracks(path):
    """[(track_id, t)] từ tracks.jsonl, sort theo t."""
    obs = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            if "track_id" not in r or "t" not in r:
                continue  # bỏ footer __DONE__ / meta line
            obs.append((r["track_id"], float(r["t"])))
    obs.sort(key=lambda x: x[1])
    return obs


def crowd_in_window(obs, ts_sorted, t_lo, t_hi):
    """(n_distinct_tracks, n_obs) của mọi obs có t trong [t_lo, t_hi]."""
    i = bisect.bisect_left(ts_sorted, t_lo)
    j = bisect.bisect_right(ts_sorted, t_hi)
    ids = set()
    for k in range(i, j):
        ids.add(obs[k][0])
    return len(ids), j - i


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tracks", required=True)
    ap.add_argument("--deaths", required=True, help="death_windows.json ([[t0,t1],...])")
    ap.add_argument("--out", required=True, help="crowd_tag.json")
    ap.add_argument("--lookback", type=float, default=2.0, help="giây pre-death (mặc định 2.0)")
    ap.add_argument("--exclude-starts", default="", help="t0 non-death phẩy-cách (spawn/menu/end)")
    ap.add_argument("--tol", type=float, default=0.05, help="dung sai khớp exclude-starts (giây)")
    args = ap.parse_args()

    obs = load_tracks(args.tracks)
    ts = [t for _, t in obs]
    with open(args.deaths, encoding="utf-8") as fh:
        windows = json.load(fh)
    excl = [float(x) for x in args.exclude_starts.split(",") if x.strip()]

    recs = []
    for t0, t1 in windows:
        t0 = float(t0)
        is_nd = any(abs(t0 - e) <= args.tol for e in excl)
        n_tr, n_ob = crowd_in_window(obs, ts, t0 - args.lookback, t0)
        if is_nd:
            tag = "non_death"
        else:
            tag = "solo" if n_tr <= 1 else "crowd"
        recs.append({
            "t_death": round(t0, 3),
            "t_window_end": round(float(t1), 3),
            "n_other_tracks": n_tr,   # MỌI track trong cửa (duel-track không cô-lập được)
            "n_obs_other": n_ob,
            "tag": tag,
        })

    n_solo = sum(1 for r in recs if r["tag"] == "solo")
    n_crowd = sum(1 for r in recs if r["tag"] == "crowd")
    n_nd = sum(1 for r in recs if r["tag"] == "non_death")
    out = {
        "LUAT_TROI_8": "THE TAG tach quan the — CAM dung lam bo loc loai chet khoi mau so aim; bay CA HAI quan the.",
        "doc_chieu": "track = detector chi chay trong duel-windows; 0-track co the la solo GIA (ngoai vung detect). n_other = moi track hien (khong co-lap duel-track).",
        "lookback_s": args.lookback,
        "n_windows_total": len(recs),
        "n_death_tagged": n_solo + n_crowd,
        "n_solo": n_solo,
        "n_crowd": n_crowd,
        "n_non_death": n_nd,
        "records": recs,
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=2)

    print(f"# crowd_tag — lookback {args.lookback}s pre-death  (THE TAG, CAM lam bo loc)")
    print(f"{'t_death':>9} {'t_end':>8} {'n_track':>8} {'n_obs':>6}  tag")
    for r in recs:
        print(f"{r['t_death']:>9.3f} {r['t_window_end']:>8.3f} "
              f"{r['n_other_tracks']:>8} {r['n_obs_other']:>6}  {r['tag']}")
    print(f"\nTONG: {len(recs)} window · death-tagged {n_solo + n_crowd} "
          f"(solo {n_solo} / crowd {n_crowd}) · non_death {n_nd}")
    print("->", args.out)


def demo():
    """self-check window-filter + tag (chạy: python crowd_tag.py --demo)."""
    obs = [(0, 9.0), (0, 9.5), (1, 9.6), (2, 9.9), (0, 20.0)]
    ts = [t for _, t in obs]
    # cửa [8,10]: track {0,1,2} = 3 track, 4 obs → crowd
    assert crowd_in_window(obs, ts, 8.0, 10.0) == (3, 4)
    # cửa [8,9.5]: track {0} chỉ obs 9.0,9.5 = 1 track, 2 obs → solo
    assert crowd_in_window(obs, ts, 8.0, 9.5) == (1, 2)
    # cửa [21,23]: rỗng → solo (0 track)
    assert crowd_in_window(obs, ts, 21.0, 23.0) == (0, 0)
    print("demo OK")


if __name__ == "__main__":
    import sys
    if "--demo" in sys.argv:
        demo()
    else:
        main()
