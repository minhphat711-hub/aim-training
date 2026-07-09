#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""tualai_harvest.py — TRẠM TUA-LÙI + BOX (SPEC v2 outputs/TUALAI_HARVEST_SPEC_2026-07-08.md).

Địch-vệt-trắng-trùm-đầu + XÁC = dấu vết của một con địch SỐNG vài trăm ms trước → tua lùi là ra
positive sạch (phương pháp 9/9, journal wf_5629bdd0). Ăn kill-window (video + kills.txt) hoặc khu
queue → mỗi event:
  rewind thô 0.2s → mịn 0.05s (ffmpeg -ss; CẤM cv2 POS_MSEC) → spark_corpse_gate chấm từng frame
  lùi tới CLEAN đầu tiên (địch sống, đầu sạch) → det CPU-EP mồi + đề xuất box 2-bước
  (body ôm silhouette; head chồng NÓC — invariant bẫy-13 head_top ≤ body_top + 0.35·body_h) →
  dedup cùng-địch (IoU≥0.5 + |Δt|≤1s giữ 1 — bài học cặp t103) → frames/ crops/ sheets/ +
  negatives/ (frame CORPSE mà whole-frame KHÔNG còn địch sống → label RỖNG) + manifest.json.

LUẬT CỨNG: FORBID_VID + VOD RANKED = từ chối chạy. Mọi output = STAGING TREO, CẤM tự ingest —
sheet chờ mắt Phát. GPU đang train → infer CPU-EP (spark_corpse_gate). Env: PYTHONUTF8=1.

Chạy:
  $env:PYTHONUTF8=1
  py tualai_harvest.py --video "D:/AIM/vod dm/<tape>.mp4" --kills kills_full.txt --out <dir>
  py tualai_harvest.py --video "D:/AIM/vod dm/<tape>.mp4" --queue <queue_dir> --out <dir>
"""
import argparse, glob, json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import spark_corpse_gate as G          # noqa: E402
from head_layer import head_from_body  # noqa: E402

# rewind params (SPEC: thô 0.2s → mịn 0.05s)
COARSE_STEP = 0.20
FINE_STEP = 0.05
MAX_BACK = 2.0            # lùi tối đa 2.0s (journal: xa nhất ~0.93s + biên)
DEDUP_IOU = 0.5
DEDUP_DT = 1.0
HEAD_BAND = 0.35         # invariant: head_top ≤ body_top + HEAD_BAND·body_h


def parse_kills(path):
    """kills.txt (space-sep) hoặc kills_full.txt (1 float/dòng) → list float giây."""
    toks = open(path, encoding="utf-8").read().replace(",", " ").split()
    out = []
    for tk in toks:
        try:
            out.append(float(tk))
        except ValueError:
            pass
    return sorted(set(round(x, 2) for x in out))


def parse_queue(qdir):
    """khu queue: mỗi *.json = {t, box?, tag?} → list dict(t, seed_box)."""
    items = []
    for f in sorted(glob.glob(os.path.join(qdir, "*.json"))):
        try:
            d = json.load(open(f, encoding="utf-8"))
        except Exception:
            continue
        for it in (d if isinstance(d, list) else [d]):
            if "t" not in it:
                continue
            box = it.get("box") or it.get("seed_box")
            items.append(dict(t=float(it["t"]),
                              seed_box=[float(v) for v in box] if box else None,
                              src_tag=it.get("tag")))
    return items


def event_seed(img, gate, cfg):
    """vị-trí xác/spark ở event frame → seed khoá đúng con địch khi rewind.
    det có box → box; corpse-green không det → bbox blob green; else None."""
    r = G.classify_frame(img, *gate, cfg)
    if r["box"] is not None:
        return r["box"], r["tag"]
    area, bbox = G.largest_green_blob(img, cfg)
    if bbox and area >= cfg["corpse_min_blob_px"]:
        return list(bbox), "CORPSE"
    return None, r["tag"]


def rewind_to_clean(video, t_event, seed, gate, cfg, cache):
    """thô 0.2s locate CLEAN gần nhất, mịn 0.05s pin frame CLEAN sát event nhất.
    Trả (live_t, result_dict) hoặc (None, None)."""
    scratch = cache["scratch"]

    def cls(t):
        t = round(t, 3)
        if t in cache["by_t"]:
            return cache["by_t"][t]
        fp = os.path.join(scratch, f"f_{int(round(t*1000)):09d}.png")
        if not G.extract_frame(video, t, fp):
            cache["by_t"][t] = None; return None
        import cv2
        img = cv2.imread(fp)
        r = G.classify_frame(img, *gate, cfg, seed_box=seed) if img is not None else None
        cache["by_t"][t] = r
        return r

    # thô: dt tăng dần → CLEAN đầu tiên = gần event nhất trong lưới thô
    coarse = None; dt = 0.0
    while dt <= MAX_BACK + 1e-9:
        r = cls(t_event - dt)
        if r and r["tag"] == "CLEAN":
            coarse = dt; break
        dt = round(dt + COARSE_STEP, 3)
    if coarse is None:
        return None, None
    # mịn: quét (coarse-COARSE_STEP, coarse] bước 0.05 → dt CLEAN NHỎ NHẤT = sát event nhất
    best_dt, best_r = coarse, cache["by_t"][round(t_event - coarse, 3)]
    d = round(coarse - COARSE_STEP + FINE_STEP, 3)
    while d < coarse - 1e-9:
        if d >= 0:
            r = cls(t_event - d)
            if r and r["tag"] == "CLEAN":
                best_dt, best_r = d, r; break
        d = round(d + FINE_STEP, 3)
    return round(t_event - best_dt, 3), best_r


def propose_boxes(body_box, W=1920, H=1080):
    """2-bước: body = det box; head = C1 derive chồng NÓC. invariant bẫy-13 kiểm được."""
    x1, y1, x2, y2 = body_box
    hx1, hy1, hx2, hy2 = head_from_body(x1, y1, x2, y2)     # C1 mắt-Phát
    bh = y2 - y1
    ok = hy1 <= y1 + HEAD_BAND * bh                          # head_top ≤ body_top + band
    def norm(b):
        a, bb, c, d = b
        return [round((a+c)/2/W, 6), round((bb+d)/2/H, 6), round((c-a)/W, 6), round((d-bb)/H, 6)]
    return dict(body_px=[round(v, 1) for v in body_box],
                head_px=[round(v, 1) for v in (hx1, hy1, hx2, hy2)],
                body_yolo="0 " + " ".join(f"{v:.6f}" for v in norm(body_box)),
                head_yolo="1 " + " ".join(f"{v:.6f}" for v in norm((hx1, hy1, hx2, hy2))),
                invariant_head_top_ok=bool(ok),
                size_wxh=[round(x2-x1, 1), round(y2-y1, 1)])


def dedup(items):
    """IoU≥0.5 + |Δt|≤1s → cùng địch, giữ 1 (dt-về-event nhỏ nhất = fresh nhất)."""
    kept = []
    for it in sorted(items, key=lambda x: x["back_dt"]):     # fresh trước
        dup = None
        for k in kept:
            if abs(k["live_t"] - it["live_t"]) <= DEDUP_DT and \
               G.iou(k["body_box"], it["body_box"]) >= DEDUP_IOU:
                dup = k; break
        if dup:
            dup.setdefault("merged", []).append(round(it["t_event"], 2))
        else:
            kept.append(it)
    return kept


def render(items, negatives, outdir):
    import cv2, numpy as np
    FR = os.path.join(outdir, "frames"); CR = os.path.join(outdir, "crops")
    SH = os.path.join(outdir, "sheets"); NEG = os.path.join(outdir, "negatives")
    for d in (FR, CR, SH, NEG):
        os.makedirs(d, exist_ok=True)
    cells = []
    for it in items:
        img = cv2.imread(it["live_png"])
        if img is None:
            continue
        H, W = img.shape[:2]
        # frame sống full-res (copy vào frames/)
        stem = it["stem"]
        cv2.imwrite(os.path.join(FR, stem + ".png"), img)
        bx = it["proposal"]["body_px"]; hd = it["proposal"]["head_px"]
        # crop ôm box + context cho mắt
        x1, y1, x2, y2 = bx; cx, cy = (x1+x2)/2, (y1+y2)/2
        half = max(70, (x2-x1)*2.2, (y2-y1)*1.2)
        cx1, cy1 = int(max(0, cx-half)), int(max(0, cy-half*1.15))
        cx2, cy2 = int(min(W, cx+half)), int(min(H, cy+half*1.15))
        crop = img[cy1:cy2, cx1:cx2].copy()
        cv2.rectangle(crop, (int(x1-cx1), int(y1-cy1)), (int(x2-cx1), int(y2-cy1)), (0, 255, 0), 2)
        cv2.rectangle(crop, (int(hd[0]-cx1), int(hd[1]-cy1)), (int(hd[2]-cx1), int(hd[3]-cy1)),
                      (255, 128, 0), 2)   # head xanh dương chồng nóc (BGR)
        cp = os.path.join(CR, stem + ".png")
        cv2.imwrite(cp, crop); it["crop_png"] = cp; cells.append(it)
    # negatives (frame CORPSE + whole-frame không địch sống → label rỗng)
    for ng in negatives:
        img = cv2.imread(ng["png"])
        if img is None:
            continue
        cv2.imwrite(os.path.join(NEG, ng["stem"] + ".png"), img)
        open(os.path.join(NEG, ng["stem"] + ".txt"), "w").close()   # 0-byte empty-negative
    # sheets ≤24 ô, caption stem·tag·live_t·size
    CELL, COLS, ROWS, CAP = 340, 6, 4, 40
    PER = COLS * ROWS
    for s in range(0, len(cells), PER):
        chunk = cells[s:s+PER]
        sheet = np.full((ROWS*(CELL+CAP), COLS*CELL, 3), 28, np.uint8)
        for j, it in enumerate(chunk):
            r, c = divmod(j, COLS)
            crop = cv2.imread(it["crop_png"])
            ch, cw = crop.shape[:2]; sc = min(CELL/cw, CELL/ch)
            nw, nh = max(1, int(cw*sc)), max(1, int(ch*sc))
            crop = cv2.resize(crop, (nw, nh), interpolation=cv2.INTER_NEAREST)
            y0, x0 = r*(CELL+CAP), c*CELL
            oy, ox = y0 + (CELL-nh)//2, x0 + (CELL-nw)//2
            sheet[oy:oy+nh, ox:ox+nw] = crop
            wh = it["proposal"]["size_wxh"]; inv = "" if it["proposal"]["invariant_head_top_ok"] else "!INV"
            cap = f'#{it["idx"]} {it["src_tag"]} live{it["live_t"]:.2f} {wh[0]:.0f}x{wh[1]:.0f} {inv}'
            cv2.putText(sheet, cap, (x0+3, y0+CELL+24), cv2.FONT_HERSHEY_SIMPLEX, 0.42,
                        (0, 255, 255), 1, cv2.LINE_AA)
        sp = os.path.join(SH, f"sheet_{s//PER:02d}.png")
        cv2.imwrite(sp, sheet); print("SHEET", sp, len(chunk))


def main():
    ap = argparse.ArgumentParser(description="Trạm tua-lùi + box 2-bước (STAGING TREO)")
    ap.add_argument("--video", required=True)
    ap.add_argument("--kills", help="kills.txt / kills_full.txt (mốc kill giây)")
    ap.add_argument("--queue", help="khu queue dir (*.json với t + box?)")
    ap.add_argument("--out", required=True, help="thư mục staging output")
    ap.add_argument("--max-events", type=int, default=0, help="giới hạn số event (0=hết) — smoke")
    a = ap.parse_args()

    if G.is_forbidden(a.video):
        sys.exit(f"FORBIDDEN video (SPEC luật cứng): {a.video}")
    if not (a.kills or a.queue):
        ap.error("cần --kills hoặc --queue")
    if not os.path.exists(a.video):
        sys.exit(f"video không tồn tại: {a.video}")

    cfg = dict(G.CONFIG)
    os.makedirs(a.out, exist_ok=True)
    scratch = os.path.join(a.out, "_scratch"); os.makedirs(scratch, exist_ok=True)
    live_dir = os.path.join(a.out, "_live"); os.makedirs(live_dir, exist_ok=True)

    if a.kills:
        events = [dict(t=t, seed_box=None, src_tag="kill") for t in parse_kills(a.kills)]
    else:
        events = parse_queue(a.queue)
    if a.max_events:
        events = events[:a.max_events]
    print(f"[tualai] video={os.path.basename(a.video)} events={len(events)} "
          f"(source={'kills' if a.kills else 'queue'})")

    gate = G.load_session(cfg)          # (sess, inp, imgsz, names, enemy)
    cache = dict(scratch=scratch, by_t={})
    import cv2

    items = []; negatives = []
    for ei, ev in enumerate(events):
        t = ev["t"]
        # event frame → seed vị-trí + xét negative
        efp = os.path.join(scratch, f"ev_{int(round(t*1000)):09d}.png")
        if not G.extract_frame(a.video, t, efp):
            continue
        eimg = cv2.imread(efp)
        if eimg is None:
            continue
        seed = ev.get("seed_box")
        if seed is None:
            seed, ev_tag = event_seed(eimg, gate, cfg)
        else:
            ev_tag = ev.get("src_tag") or "queue"
        # negative: CORPSE + whole-frame KHÔNG còn địch sống (det=0) → empty-negative
        er = G.classify_frame(eimg, *gate, cfg, seed_box=seed)
        if er["n_det"] == 0:
            area, _ = G.largest_green_blob(eimg, cfg)
            if area >= cfg["corpse_min_blob_px"]:
                stem = f"neg_corpse_{int(round(t*100)):08d}"
                cv2.imwrite(os.path.join(live_dir, stem + ".png"), eimg)
                negatives.append(dict(stem=stem, png=os.path.join(live_dir, stem + ".png"),
                                      t_event=round(t, 3), green_px=area))
        # rewind → CLEAN
        live_t, r = rewind_to_clean(a.video, t, seed, gate, cfg, cache)
        if live_t is None or r is None or r.get("box") is None:
            print(f"  [{ei}] t={t:.2f} NO-CLEAN (src={ev_tag})"); continue
        # frame sống full-res (từ cache scratch → _live)
        src_fp = os.path.join(scratch, f"f_{int(round(live_t*1000)):09d}.png")
        stem = f"live_{int(round(live_t*100)):08d}"
        live_png = os.path.join(live_dir, stem + ".png")
        if os.path.exists(src_fp):
            img = cv2.imread(src_fp); cv2.imwrite(live_png, img)
        else:
            G.extract_frame(a.video, live_t, live_png)
        prop = propose_boxes(r["box"])
        items.append(dict(idx=0, t_event=round(t, 3), live_t=live_t,
                          back_dt=round(t - live_t, 3), src_tag=ev_tag,
                          body_box=[float(v) for v in r["box"]], conf=r["conf"],
                          live_png=live_png, stem=stem, proposal=prop,
                          invariant_ok=prop["invariant_head_top_ok"]))
        print(f"  [{ei}] t={t:.2f} → live={live_t:.2f} (back {t-live_t:.2f}s) "
              f"src={ev_tag} box={prop['size_wxh']} inv={'OK' if prop['invariant_head_top_ok'] else 'BAD'}")

    kept = dedup(items)
    for i, it in enumerate(kept):
        it["idx"] = i
    render(kept, negatives, a.out)

    n_tiny = sum(1 for it in kept if it["proposal"]["size_wxh"][0] < 28)
    n_badinv = sum(1 for it in kept if not it["invariant_ok"])
    man = dict(
        tool="tualai_harvest.py v1", video=os.path.basename(a.video),
        gate_config={k: cfg[k] for k in ("det_conf", "spark_ratio", "corpse_green_ratio",
                                         "fallen_aspect", "head_band_frac")},
        rewind=dict(coarse=COARSE_STEP, fine=FINE_STEP, max_back=MAX_BACK),
        n_events=len(events), n_positive=len(kept), n_tiny_lt28=n_tiny,
        n_bad_invariant=n_badinv, n_negatives=len(negatives),
        STATUS="STAGING TREO — CẤM ingest, chờ mắt Phát duyệt sheet",
        positives=[{k: it[k] for k in ("idx", "stem", "t_event", "live_t", "back_dt",
                                       "src_tag", "conf", "proposal")} | {"merged": it.get("merged", [])}
                   for it in kept],
        negatives=[dict(stem=n["stem"], t_event=n["t_event"], green_px=n["green_px"],
                        label="empty_corpse_negative") for n in negatives])
    json.dump(man, open(os.path.join(a.out, "manifest.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print(f"\n[MANIFEST] {os.path.join(a.out, 'manifest.json')}")
    print(f"positives={len(kept)}  tiny(<28px)={n_tiny}  bad_invariant={n_badinv}  "
          f"negatives={len(negatives)}")
    print("⚠ TREO-CHO-MAT-PHAT: mọi box = ĐỀ XUẤT máy, CẤM ingest pool/shards. "
          "Sheet chờ mắt Phát ratify.")


if __name__ == "__main__":
    main()
