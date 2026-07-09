#!/usr/bin/env python3
"""weapon_split.py — gan TEN SUNG cho tung combat-shot (OCR HUD phai) + split settled-fire% theo sung.

Vi sao: [GIA THUYET COACH ranked 07-02] "vu-khi-ep-confirm (Op/scope) -> phanh tu bat"
(m1: mang 7-kill Operator; m2: Op cuoi tran tot). Kiem = can settled-fire% per-weapon.
Ten sung hien CHU TRANG SANG o panel vu-khi ben phai (sung khong cam = xam mo) ->
threshold sang truoc OCR de chi con ten sung DANG CAM.

Settled-fire per shot: pre60_path = tong |dx|+|dy| 60ms truoc click < 250 counts = SETTLED
(cung dinh nghia fire_consistency / CLAUDE.md). Tinh truc tiep tu mouse csv — KHONG doc lai
tool khac de khoi lech dinh nghia.

Vi du:
  $env:PYTHONUTF8=1; & D:\\AIM\\.venv\\Scripts\\python.exe D:\\AIM\\tools\\weapon_split.py `
    --video <vod> --mouse <csv> --offset 1.38 --times <combat_shot_times_video.json> --out <dir>

Output: weapon_shots.csv (t_video, weapon, family, pre60_path, settled) + summary JSON stdout.
Deterministic tru OCR (tesseract eng, full path). Frame seek = ffmpeg -ss (KHONG cv2 POS_MSEC).
"""
import argparse, csv, json, math, os, subprocess, sys, tempfile, unicodedata

TESS = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
ROI_WPANEL = (0.855, 0.585, 0.998, 0.885)   # panel vu-khi phai: phu ca slot dao/sidearm/rifle

LEX = {  # strip-dau UPPER -> (weapon, family)
    "VANDAL": ("VANDAL", "RIFLE"), "PHANTOM": ("PHANTOM", "RIFLE"), "BULLDOG": ("BULLDOG", "RIFLE"),
    "GUARDIAN": ("GUARDIAN", "CONFIRM"), "OPERATOR": ("OPERATOR", "CONFIRM"),
    "MARSHAL": ("MARSHAL", "CONFIRM"), "OUTLAW": ("OUTLAW", "CONFIRM"),
    "SHERIFF": ("SHERIFF", "SIDEARM"), "GHOST": ("GHOST", "SIDEARM"), "CLASSIC": ("CLASSIC", "SIDEARM"),
    "FRENZY": ("FRENZY", "SIDEARM"), "SHORTY": ("SHORTY", "SIDEARM"),
    "SPECTRE": ("SPECTRE", "SMG"), "STINGER": ("STINGER", "SMG"),
    "ODIN": ("ODIN", "HEAVY"), "ARES": ("ARES", "HEAVY"), "JUDGE": ("JUDGE", "SHOTGUN"), "BUCKY": ("BUCKY", "SHOTGUN"),
    "CAN CHIEN": ("MELEE", "MELEE"),
}


def strip_dau(s):
    s = unicodedata.normalize("NFD", s)
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return s.replace("đ", "d").replace("Đ", "D").upper()


def wilson(k, n):
    if n == 0:
        return (0.0, 0.0, 1.0)
    z = 1.959964; p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (p, max(0.0, c - h), min(1.0, c + h))


def grab(video, t):
    tmp = tempfile.mktemp(suffix=".png")
    try:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, t):.3f}",
                        "-i", video, "-frames:v", "1", tmp], capture_output=True, timeout=60)
        import cv2
        return cv2.imread(tmp)
    except Exception:
        return None
    finally:
        try: os.remove(tmp)
        except OSError: pass


def is_scoped(fr):
    """Op/scope ADS = vignette den 4 goc + HUD panel AN. 4 patch goc toi (<28) + tam sang hon han."""
    import numpy as np
    H, W = fr.shape[:2]
    g = fr.mean(axis=2)
    ps = [g[0:int(0.10*H), 0:int(0.06*W)], g[0:int(0.10*H), int(0.94*W):W],
          g[int(0.90*H):H, 0:int(0.06*W)], g[int(0.90*H):H, int(0.94*W):W]]
    corners = sum(float(p.mean()) for p in ps) / 4
    center = float(g[int(0.35*H):int(0.65*H), int(0.35*W):int(0.65*W)].mean())
    return corners < 28 and center > corners * 3


def ocr_weapon(fr):
    import cv2, numpy as np
    H, W = fr.shape[:2]
    c = fr[int(ROI_WPANEL[1]*H):int(ROI_WPANEL[3]*H), int(ROI_WPANEL[0]*W):int(ROI_WPANEL[2]*W)]
    g = cv2.cvtColor(c, cv2.COLOR_BGR2GRAY)
    # ten sung dang cam = SANG (>=190); ten mo/xam bi ha xuong den -> OCR chi con ten dang cam
    bw = np.where(g >= 190, g, 0).astype("uint8")
    bw = cv2.resize(bw, (bw.shape[1] * 3, bw.shape[0] * 3), interpolation=cv2.INTER_CUBIC)
    tmp = tempfile.mktemp(suffix=".png"); cv2.imwrite(tmp, bw)
    try:
        r = subprocess.run([TESS, tmp, "stdout", "--psm", "6", "-l", "eng"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        tx = strip_dau((r.stdout or ""))
    except Exception:
        tx = ""
    finally:
        try: os.remove(tmp)
        except OSError: pass
    for key, (wp, fam) in LEX.items():
        if key in tx:
            return wp, fam, tx.replace("\n", "|")[:60]
    return None, None, tx.replace("\n", "|")[:60]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True)
    ap.add_argument("--mouse", required=True)
    ap.add_argument("--offset", type=float, required=True, help="video = mouse + offset (giay)")
    ap.add_argument("--times", required=True, help="JSON list moc shot GIO VIDEO (combat_shot_times_video.json)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--settle-win", type=float, default=60.0, help="ms cua so pre-path")
    ap.add_argument("--settle-thr", type=float, default=250.0, help="counts: pre_path < thr = SETTLED")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    sys.path.insert(0, r"D:\AIM\skills\fight-zones\scripts")
    import read_csv as R
    cpi, samples = R.load(a.mouse)           # samples: (t_ms, dx, dy, btn?)
    times_v = sorted(json.load(open(a.times)))

    # pre60_path per shot (giong dinh nghia fire_consistency: tong |dx|+|dy| trong 60ms truoc click)
    ts = [s[0] for s in samples]
    import bisect
    rows = []
    for tv in times_v:
        tm = (tv - a.offset) * 1000.0        # gio MOUSE ms
        i1 = bisect.bisect_right(ts, tm)
        i0 = bisect.bisect_left(ts, tm - a.settle_win)
        path = sum(abs(samples[i][1]) + abs(samples[i][2]) for i in range(i0, i1))
        fr = grab(a.video, tv)
        wp, fam, raw = (None, None, "") if fr is None else ocr_weapon(fr)
        scoped = bool(fr is not None and is_scoped(fr))
        if wp is None and not scoped:
            # fallback: frame t-0.6s — flash/nen-sang la transient, sung hiem khi doi trong 0.6s
            fr2 = grab(a.video, tv - 0.6)
            if fr2 is not None:
                wp, fam, raw2 = ocr_weapon(fr2)
                if wp:
                    raw = raw2 + "|fb-0.6s"
                if wp is None and is_scoped(fr2):
                    scoped = True
        if scoped:
            wp, fam = "SCOPED", "CONFIRM"    # Op/sniper/rifle-ADS: panel AN khi scope -> lop rieng
        rows.append({"t_video": round(tv, 3), "weapon": wp or "UNKNOWN", "family": fam or "UNKNOWN",
                     "pre60_path": round(path, 1), "settled": int(path < a.settle_thr), "ocr_raw": raw})

    with open(os.path.join(a.out, "weapon_shots.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)

    def agg(keyfn):
        out = {}
        for r in rows:
            k = keyfn(r)
            out.setdefault(k, [0, 0])
            out[k][1] += 1; out[k][0] += r["settled"]
        return {k: {"settled": v[0], "n": v[1],
                    "pct": round(100 * wilson(v[0], v[1])[0], 1),
                    "ci95": [round(100 * x, 1) for x in wilson(v[0], v[1])[1:]]}
                for k, v in sorted(out.items(), key=lambda x: -x[1][1])}

    summ = {"n_shots": len(rows), "ocr_unknown": sum(1 for r in rows if r["weapon"] == "UNKNOWN"),
            "by_weapon": agg(lambda r: r["weapon"]), "by_family": agg(lambda r: r["family"]),
            "note": "settled = pre60_path<250 (mouse-native, cung dinh nghia fire_consistency); "
                    "UNKNOWN = OCR truot (flash/che) — bao ti le, dung suy dien",
            "out": os.path.join(a.out, "weapon_shots.csv")}
    print(json.dumps(summ, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
