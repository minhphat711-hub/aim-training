#!/usr/bin/env python3
"""shot_error_ocr.py — harvest overlay NATIVE "Do Lech Ban" (Shooting Error, don vi do)
tu VOD ranked/DM Valorant tai cac moc ban (RANKED 07-02: Phat BAT overlay nay + FPS client).

Vi sao: day la so do-lech-tam LUC BAN do CHINH ENGINE in ra man hinh — nguon raw-aim
native duy nhat co trong ranked (khong can mod/API). OCR no tai moc shot = per-shot
engine-adjacent data, cung ho "NATIVE-SURFACE #1" voi hit-map AimLab.

★ SEMANTICS DA CALIB (Range 07-06 RUN-2, memo outputs/CALIB_RANGE_2026-07-06.md):
  - 2 so TRANG trong box (val_top_deg/val_bot_deg) = NHAN TRUC Y cua graph, KHONG phai
    loi per-shot: top = max-cua-so ~4s cua peak loi (san 0.20), bot = 0.00 co dinh.
    Chi doc-CHIEU (proxy "gan day co vien loi > san khong"). Van xuat de doi chieu.
  - Tin hieu THAT per-shot = so VANG cot phai (val_vang_deg) = loi-luc-ban per-VIEN (do)
    (0.20 = Phantom dung-im vien-1; 0.28 = vien-2 recoil khi hold >= 90.9ms).
    Hien +0.06..+0.13s sau bop, tat/quay ve 0.00 ~+0.25-0.35s.
  - So TEAL duoi so vang (val_teal_deg) = loi-di-chuyen-chan [GIA THUYET] (0.00 dung im).
  - Overlay KHONG do duoc "bop-truoc-khi-settle" (flick khong doi so — Valorant khong
    phat xoay-tam); gia tri = phat hien spray (vang > base per-weapon) + ban-khi-di-chuyen.

★ CACH DOC (v2 07-06, thay grayscale-psm6 cu — Phat duyet tron goi lo Fable A->Z):
  - So vang/teal = chu 8-10px anti-alias tren nen game bat ky, killfeed de len → grayscale
    OCR mot-frame gan nhu mu (do thuc: 2/12 tren ca tape calib SACH). Duong song:
    (1) WINDOW-SCAN: doc MOI frame trong cua so [t+0.05, t+0.33] (gia tri latch ~0.2s,
        HUD tinh — 1 lenh ffmpeg crop burst ~34 frame nho, re);
    (2) per-frame: chroma-channel (vang = min(R,G)-B; teal = min(G,B)-R) → bo 5 cot trai
        (marker-bar strip-chart) → row-band adaptive → stretch tuong-phan → tesseract psm7;
    (3) VOTE: chi tin parse STRICT dang d.dd (fallback 3-digit "020"→0.20 vi dau cham hay
        rot); voi VANG loai phieu 0.00 (0.00 = idle/stale, vien that co san spread >0);
        gia tri dau tien dat >=2 phieu theo thu tu thoi gian thang → lag_vang = phieu dau.
  - Calib nghiem thu (tape Range 07-06, 12 vien GT): v1 single-frame 2/12 → v2 window-vote
    10/12 doc, 8/12 exact-match GT (2 vien fail = nen vang-nau dong mau).
  - --lag van la moc doc 2 so TRANG (1 frame) + fallback khi --no-window.

Input --times: file JSON list [t1,t2,...] (GIO VIDEO, giay) hoac chuoi phay-cach.
    Khuyen nghi: chi dua shot COMBAT trong play_windows / bullets.csv da dead-gate.
Output: shot_error.csv (t_video, val_vang_deg, lag_vang, n_votes, val_teal_deg,
    val_top_deg, val_bot_deg, raw_text, flag) + summary JSON stdout.
    --dump-votes: them votes.json (per-frame raw parse — evidence/debug).

Vi du:
  $env:PYTHONUTF8=1; & D:\\AIM\\.venv\\Scripts\\python.exe D:\\AIM\\tools\\shot_error_ocr.py `
     --video "D:\\AIM\\vod dm\\<tape>.mp4" --times bullets_times.json --out <dir>
  --probe: dump crop PNG de mat kiem ROI (khong OCR).
"""
import argparse, csv, glob, json, os, re, shutil, subprocess, tempfile
from collections import Counter

TESS = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
# box "Do Lech Ban": label y~0.205-0.219, box gia tri y~0.219-0.253 (2 so TRANG nhan-truc)
ROI_ERR = (0.9245, 0.200, 0.9995, 0.256)
# cot so per-vien BEN PHAI box: VANG tren / TEAL duoi (digits y~0.216-0.244, x~0.980-0.997)
ROI_NUM = (0.977, 0.205, 0.9995, 0.262)
WIN0, WIN1 = 0.05, 0.33  # cua so quet so vang quanh t_shot (onset +0.06..0.13, tat ~+0.3)


def tess_ocr(img, psm="6", whitelist="0123456789.°oO"):
    import cv2
    tmp = tempfile.mktemp(suffix=".png"); cv2.imwrite(tmp, img)
    try:
        r = subprocess.run([TESS, tmp, "stdout", "--psm", psm, "-l", "eng", "--dpi", "300",
                            "-c", f"tessedit_char_whitelist={whitelist}"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        return (r.stdout or "").strip()
    except Exception:
        return ""
    finally:
        try: os.remove(tmp)
        except OSError: pass


def ocr_one(img):
    import cv2
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    g = cv2.resize(g, (g.shape[1] * 4, g.shape[0] * 4), interpolation=cv2.INTER_CUBIC)
    return tess_ocr(g, psm="6")


def parse_vals(tx):
    # "0.20" "0.00" ... — nhan ca 'o'/'O' lam 0 (tesseract hay lan)
    tx2 = tx.replace("o", "0").replace("O", "0").replace("°", " ")
    return [float(m) for m in re.findall(r"\d+\.\d+", tx2)]


def parse_graded(tx):
    """Parse 1 gia tri tu raw OCR cua MOT dong so (format overlay = d.dd co dinh).
    Tra (val, grade): 2 = strict d.dd (tin); 1 = suy-dang ("020"→0.20 dau-cham-rot,
    ".20"/"20"→0.20 so-0-dau-bi-cat); 0 = fail."""
    m = re.search(r"(\d)\.(\d{2})", tx)
    if m:
        v = float(m.group(0))
        return (v, 2) if 0.0 <= v < 10.0 else (None, 0)
    d = re.sub(r"\D", "", tx)
    if len(d) == 3:
        v = float(d[0] + "." + d[1:])
        return (v, 1) if 0.0 <= v < 10.0 else (None, 0)
    if len(d) == 2:
        # 2 ky tu tu "d1.d2d3": '02' = thay 0+2 cua "0.2x" → 0.2; '20' = thay 2+0 cua
        # "[0.]20" → 0.20. Ca hai quy ve cung float khi gia tri that 0.20 → phieu GOP.
        v = float("0." + d[1]) if d[0] == "0" else float("0." + d)
        return (v, 1)
    return (None, 0)


def read_num_frame(img, mode):
    """Doc 1 dong so mau tu crop ROI_NUM cua MOT frame. Tra raw text ('' = khong doc)."""
    import cv2, numpy as np
    b, g, r = cv2.split(img.astype(np.int16))
    s = np.minimum(r, g) - b if mode == "yellow" else np.minimum(g, b) - r
    sc = np.clip(s, 0, 255).astype(np.uint8)[:, 5:]  # bo 5 cot trai = marker-bar
    if int(np.count_nonzero(sc > 60)) < 15:
        return ""
    prof = sc.sum(axis=1).astype(float)
    rows = np.where(prof > 0.35 * prof.max())[0]
    y0, y1 = max(0, rows.min() - 2), min(sc.shape[0], rows.max() + 3)
    if y1 - y0 < 6 or y1 - y0 > 25:  # band phai co chieu-cao-chu (~8-12px @1080p)
        return ""
    band = sc[y0:y1]
    up = cv2.resize(band, (band.shape[1] * 4, band.shape[0] * 4), interpolation=cv2.INTER_CUBIC)
    med = int(np.median(up)); hi = int(np.percentile(up, 99.5))
    if hi - med < 25:
        return ""
    st = np.clip((up.astype(np.int16) - med) * (255 / max(1, hi - med)), 0, 255).astype(np.uint8)
    return tess_ocr(255 - st, psm="7", whitelist="0123456789.")


def vote(votes, exclude_zero):
    """votes = [(lag, val, grade)] grade>=1. MAJORITY tren moi phieu; tie-break: (a) co
    phieu strict, (b) phieu som hon (phieu tre hay la gia-tri-ke-tiep/fade). Can >=2 phieu
    — phieu-don do thuc 0/2 dung tren calib → bo, tra None (precision > recall).
    Tra (val, lag, n_votes)."""
    if exclude_zero:
        votes = [v for v in votes if v[1] > 0.0]
    if not votes:
        return None, None, 0
    cnt = Counter(v for _, v, _ in votes)
    best = max(cnt.items(), key=lambda kv: (kv[1],
               any(g == 2 for _, v, g in votes if v == kv[0]),
               -min(l for l, v, _ in votes if v == kv[0])))
    val, n = best
    if n < 2:
        return None, None, 0
    lag = min(l for l, v, _ in votes if v == val)
    return val, lag, n


def read_window(video, t, tmpdir):
    """Quet cua so [t+WIN0, t+WIN1]: 1 lenh ffmpeg burst-crop ROI_NUM → doc vang+teal moi
    frame → vote. Tra dict + per-frame raw (cho --dump-votes)."""
    import cv2
    shutil.rmtree(tmpdir, ignore_errors=True); os.makedirs(tmpdir)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, t + WIN0):.3f}",
                    "-i", video, "-t", f"{WIN1 - WIN0:.3f}",
                    "-vf", "crop=trunc(iw*0.023/2)*2:trunc(ih*0.057/2)*2:iw*0.977:ih*0.205",
                    os.path.join(tmpdir, "b%03d.png")], capture_output=True, timeout=120)
    vy, vt, raw = [], [], []
    for p in sorted(glob.glob(os.path.join(tmpdir, "*.png"))):
        i = int(os.path.basename(p)[1:4])
        lag = round(WIN0 + (i - 1) / 120.0, 3)  # fps chi anh huong nhan lag, khong anh huong doc
        img = cv2.imread(p)
        if img is None: continue
        ty = read_num_frame(img, "yellow")
        tt = read_num_frame(img, "teal")
        raw.append({"lag": lag, "vang": ty, "teal": tt})
        for tx, acc in ((ty, vy), (tt, vt)):
            v, g = parse_graded(tx)
            if v is not None: acc.append((lag, v, g))
    val_y, lag_y, n_y = vote(vy, exclude_zero=True)   # vang: 0.00 = idle/stale, khong phai vien
    val_t, _, _ = vote(vt, exclude_zero=False)         # teal: 0.00 la gia tri that (dung im)
    shutil.rmtree(tmpdir, ignore_errors=True)
    return {"val_vang_deg": val_y, "lag_vang": lag_y, "n_votes": n_y, "val_teal_deg": val_t}, raw


def _selftest():
    assert parse_graded("0.28") == (0.28, 2)
    assert parse_graded("020") == (0.2, 1)
    assert parse_graded("20")[0] == 0.2 and parse_graded("02")[0] == 0.2
    assert parse_graded(".") == (None, 0) and parse_graded("") == (None, 0)
    # vote: loai 0.00 stale; majority strict thang cluster suy-dang; phieu-don = None
    v = [(0.05, 0.0, 2)] * 5 + [(0.13, 0.26, 1)] * 4 + [(0.14, 0.30, 2)] * 5
    assert vote(v, exclude_zero=True)[0] == 0.30
    assert vote([(0.1, 0.24, 2)], exclude_zero=True) == (None, None, 0)
    assert vote([(0.1, 0.0, 2)] * 3, exclude_zero=False)[0] == 0.0
    print("selftest OK")


def main():
    import sys
    if "--selftest" in sys.argv:
        _selftest(); return
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True)
    ap.add_argument("--times", required=True, help="JSON file [t,...] hoac chuoi phay-cach (GIO VIDEO)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--lag", type=float, default=0.13,
                    help="moc doc 2 so TRANG nhan-truc + fallback --no-window (default 0.13, doi tu 0.25 ngay 07-06: so vang hien +0.06..+0.13s)")
    ap.add_argument("--no-window", action="store_true",
                    help="tat window-scan, doc so vang 1 frame tai t+lag (kem tin — chi debug)")
    ap.add_argument("--dump-votes", action="store_true", help="ghi votes.json per-frame (evidence)")
    ap.add_argument("--probe", action="store_true", help="chi dump crop PNG, khong OCR")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    import cv2

    if os.path.exists(a.times):
        times = json.load(open(a.times))
    else:
        times = [float(x) for x in a.times.split(",") if x.strip()]

    def grab(t):
        # ffmpeg -ss seek CHINH XAC — cv2 POS_MSEC snap keyframe (~8s OBS) grab nham frame
        tmp = tempfile.mktemp(suffix=".png")
        try:
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, t):.3f}",
                            "-i", a.video, "-frames:v", "1", tmp], capture_output=True, timeout=60)
            return cv2.imread(tmp)
        except Exception:
            return None
        finally:
            try: os.remove(tmp)
            except OSError: pass

    def crop(fr, roi):
        H, W = fr.shape[:2]
        return fr[int(roi[1]*H):int(roi[3]*H), int(roi[0]*W):int(roi[2]*W)]

    burst_tmp = os.path.join(a.out, ".burst_tmp")
    rows, votes_dump = [], {}
    for k, t in enumerate(sorted(times)):
        fr = grab(t + a.lag)
        if fr is None:
            rows.append({"t_video": round(t, 3), "raw_text": "", "val_top_deg": None, "val_bot_deg": None,
                         "vals_all": "", "val_vang_deg": None, "lag_vang": None, "n_votes": 0,
                         "val_teal_deg": None, "flag": "no_frame"}); continue
        c = crop(fr, ROI_ERR)
        if a.probe:
            cv2.imwrite(os.path.join(a.out, f"probe_{k:03d}_{t:.1f}s.png"),
                        cv2.resize(c, (c.shape[1]*4, c.shape[0]*4), interpolation=cv2.INTER_NEAREST))
            cn = crop(fr, ROI_NUM)
            cv2.imwrite(os.path.join(a.out, f"probe_{k:03d}_{t:.1f}s_num.png"),
                        cv2.resize(cn, (cn.shape[1]*8, cn.shape[0]*8), interpolation=cv2.INTER_NEAREST))
            continue
        tx = ocr_one(c)
        vals = parse_vals(tx)
        if a.no_window:
            ty = read_num_frame(crop(fr, ROI_NUM), "yellow")
            v, g = parse_graded(ty)
            num = {"val_vang_deg": v if (v or 0) > 0 else None, "lag_vang": a.lag if v else None,
                   "n_votes": 1 if v else 0, "val_teal_deg": None}
            raw = [{"lag": a.lag, "vang": ty, "teal": ""}]
        else:
            num, raw = read_window(a.video, t, burst_tmp)
        if a.dump_votes:
            votes_dump[f"{t:.3f}"] = raw
        rows.append({"t_video": round(t, 3), "raw_text": tx.replace("\n", "|"),
                     "val_top_deg": vals[0] if vals else None,
                     "val_bot_deg": vals[1] if len(vals) > 1 else None,
                     "vals_all": ";".join(str(v) for v in vals),
                     **num,
                     "flag": "ok" if (vals or num["val_vang_deg"] is not None) else "ocr_empty"})
    if a.probe:
        print(f"probe -> {a.out}"); return

    with open(os.path.join(a.out, "shot_error.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["t_video", "val_vang_deg", "lag_vang", "n_votes", "val_teal_deg",
                                          "val_top_deg", "val_bot_deg", "vals_all", "raw_text", "flag"])
        w.writeheader(); w.writerows(rows)
    if a.dump_votes:
        json.dump(votes_dump, open(os.path.join(a.out, "votes.json"), "w"), indent=0)
    n_ok = sum(1 for r in rows if r["flag"] == "ok")
    n_vang = sum(1 for r in rows if r["val_vang_deg"] is not None)
    if rows and n_vang == 0:
        print("[WARN] ============================================================")
        print("[WARN] 0 so VANG doc duoc tren", len(rows), "moc — overlay TAT? ROI lech? tape khong bat panel?")
        print("[WARN] Chay --probe kiem *_num.png bang mat truoc khi tin ket qua nay.")
        print("[WARN] ============================================================")
    print(json.dumps({"n_times": len(rows), "n_ocr_ok": n_ok, "n_vang": n_vang,
                      "vang_rate": round(n_vang / len(rows), 3) if rows else None,
                      "note": "val_vang_deg = per-shot loi-luc-ban (calib 07-06); val_top/bot = nhan truc, doc-CHIEU",
                      "out": os.path.join(a.out, "shot_error.csv")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
