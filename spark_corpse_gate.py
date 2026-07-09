#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""spark_corpse_gate.py — BỘ PHÂN LOẠI frame: CLEAN / HIT_SPARK / CORPSE / NONE.

Trái tim khâu MÁY-TUA-LẠI (SPEC v2 outputs/TUALAI_HARVEST_SPEC_2026-07-08.md). Cho một
frame (ảnh / video+mốc-t), dùng best.onnx (CPU-EP, imgsz 1280) làm mồi vùng địch rồi
heuristic pixel trong/quanh box để dán nhãn:

  CLEAN     = có det địch, đầu KHÔNG vệt trắng, không phải xác → box thẳng như thường.
  HIT_SPARK = cụm pixel cháy-sáng (hot-white V cao S thấp) đè band NÓC-box (vùng đầu).
              (mẫu mắt chuẩn dev: exam k13 t101@190.3 — CHỈ để calib mắt-dev, CẤM vào queue.)
  CORPSE    = VFX tan xanh-lá (blob green lớn) HOẶC silhouette đổ (aspect w>h bất thường).
  NONE      = không det + không seed → không localize được → bỏ.

Ngưỡng ĐỂ CONFIG (calib được sau) — KHÔNG chôn số ma thuật rải rác. Env: PYTHONUTF8=1.
GPU đang train v353 → infer CPU-EP TƯỜNG MINH mọi chỗ (không đụng CUDA).

Provenance: tái dùng khung infer của yolo_dx (onnx_infer/resolve_model_meta) + convention
hot-white V>=230 & S<=55 từ RUNBOOK_AGENT29 §3 (head_refit / ASTRA_FIX_v3). Xanh-lá tránh
viền-địch VÀNG (H<35) bằng ngưỡng H>=40. Rewind-scan/box do tualai_harvest.py điều phối.

Chạy:
  $env:PYTHONUTF8=1
  py spark_corpse_gate.py --frame path.png [--seed-box x1,y1,x2,y2]
  py spark_corpse_gate.py --video "D:/AIM/vod dm/<tape>.mp4" --times 74.55,74.75,74.95 --out out.jsonl
  py spark_corpse_gate.py --selfcheck        # assert heuristic (không cần model/video)
  py spark_corpse_gate.py --dump-config
"""
import argparse, json, os, subprocess, sys

# ---- CONFIG: mọi ngưỡng ở ĐÂY (calib sau) ---------------------------------------------
CONFIG = dict(
    onnx=r"D:/AIM/best.onnx",
    imgsz=1280,                 # HARD: input model = 1280; default cũ 640 = SAI NGẦM
    names="Body,Head",
    enemy="Body",
    det_conf=0.25,              # ngưỡng det làm mồi vùng địch
    det_nms=0.45,
    # HIT_SPARK — hot-white đè band nóc-box (vùng đầu). Spark Valorant = burst CHÁY-SÁNG
    # lõi-trắng + quầng ẤM (H~12-24) → V rất cao nhưng S KHÔNG thấp như pure-white; nới S để
    # bắt quầng nhưng ép V≥245 để né viền-vàng-địch (S cao V vừa). Calib trên k13 (mẫu chuẩn
    # spec, band ratio 0.048) vs t103 CLEAN (≤0.020) + dying (0.0345) — n nhỏ, PHÁT tinh chỉnh
    # sáng 07-09 trên sheet. ponytail: 1 mẫu spark; knob mở sẵn, đừng over-tune ở đây.
    hotwhite_v=245, hotwhite_s=100,  # HSV hot-white (V rất cao; S nới cho quầng-ấm spark)
    head_band_frac=0.35,             # band NÓC = top 35% chiều cao body-box = vùng đầu
    spark_ratio=0.040,               # tỉ lệ hot-white trong band nóc >= ngưỡng → HIT_SPARK
    # CORPSE — VFX tan xanh-lá / silhouette đổ
    green_h_lo=40, green_h_hi=95,    # OpenCV hue xanh-lá→teal (VÀNG viền-địch H<40 → loại)
    green_s_min=60, green_v_min=55,  # xanh có độ bão hoà (loại xám nền)
    corpse_pad=0.6,                  # mở rộng box theo frac để bắt VFX quanh xác
    corpse_green_ratio=0.05,         # tỉ lệ green trong box+pad >= ngưỡng → CORPSE
    fallen_aspect=1.15,              # det box w/h > ngưỡng = silhouette đổ ngang → CORPSE
    corpse_min_blob_px=400,          # (whole-frame negatives) blob green >= px = có xác
)

FORBID_VID = {"2026-07-04 16-52-54.mp4", "2026-07-04 17-05-00.mp4",
              "2026-07-08 15-29-58.mp4", "2026-07-08 15-36-10.mp4"}


def is_forbidden(path):
    base = os.path.basename(str(path))
    if base in FORBID_VID:
        return True
    return "vod ranked" in str(path).replace("\\", "/").lower()


# ---- model -----------------------------------------------------------------------------
def load_session(cfg=CONFIG):
    """(sess, inp_name, imgsz, names, enemy) — CPU-EP tường minh, cờ ép để né default drift."""
    sys.path.insert(0, r"D:/AIM/skills/yolo-dx/scripts")
    import onnxruntime as ort
    from yolo_dx import resolve_model_meta
    so = ort.SessionOptions()
    cores = os.cpu_count() or 8
    so.intra_op_num_threads = max(4, min(12, cores - 4))
    sess = ort.InferenceSession(cfg["onnx"], sess_options=so,
                                providers=["CPUExecutionProvider"])
    names, imgsz, enemy = resolve_model_meta(sess, cfg["names"], cfg["imgsz"], cfg["enemy"])
    imgsz = cfg["imgsz"]        # HARD
    return sess, sess.get_inputs()[0].name, imgsz, names, enemy


def _infer(sess, inp, img, imgsz, names, enemy, cfg):
    from yolo_dx import onnx_infer
    return onnx_infer(sess, inp, img, imgsz, names, enemy,
                      cfg["det_conf"], cfg["det_nms"], extra_cls="Head")


def iou(a, b):
    ix1 = max(a[0], b[0]); iy1 = max(a[1], b[1])
    ix2 = min(a[2], b[2]); iy2 = min(a[3], b[3])
    iw = max(0.0, ix2 - ix1); ih = max(0.0, iy2 - iy1); inter = iw * ih
    ua = (a[2]-a[0])*(a[3]-a[1]) + (b[2]-b[0])*(b[3]-b[1]) - inter
    return inter / ua if ua > 0 else 0.0


# ---- pixel metrics ---------------------------------------------------------------------
def _clip_box(box, W, H):
    x1, y1, x2, y2 = box
    return (max(0, int(round(x1))), max(0, int(round(y1))),
            min(W, int(round(x2))), min(H, int(round(y2))))


def compute_metrics(img, box, cfg=CONFIG):
    """spark_ratio (hot-white band nóc), green_ratio (box+pad), aspect (w/h). numpy/cv2."""
    import cv2, numpy as np
    H, W = img.shape[:2]
    x1, y1, x2, y2 = _clip_box(box, W, H)
    bw, bh = max(1, x2 - x1), max(1, y2 - y1)
    aspect = bw / bh
    # band nóc = top head_band_frac của body-box
    band_y2 = min(H, y1 + max(1, int(round(cfg["head_band_frac"] * bh))))
    band = img[y1:band_y2, x1:x2]
    spark_ratio = 0.0
    if band.size:
        hsv = cv2.cvtColor(band, cv2.COLOR_BGR2HSV)
        m = (hsv[:, :, 2] >= cfg["hotwhite_v"]) & (hsv[:, :, 1] <= cfg["hotwhite_s"])
        spark_ratio = float(m.sum()) / m.size
    # green quanh box (mở rộng pad)
    px = int(round(cfg["corpse_pad"] * bw)); py = int(round(cfg["corpse_pad"] * bh))
    gx1, gy1 = max(0, x1 - px), max(0, y1 - py)
    gx2, gy2 = min(W, x2 + px), min(H, y2 + py)
    reg = img[gy1:gy2, gx1:gx2]
    green_ratio = 0.0
    if reg.size:
        hsv = cv2.cvtColor(reg, cv2.COLOR_BGR2HSV)
        gm = ((hsv[:, :, 0] >= cfg["green_h_lo"]) & (hsv[:, :, 0] <= cfg["green_h_hi"]) &
              (hsv[:, :, 1] >= cfg["green_s_min"]) & (hsv[:, :, 2] >= cfg["green_v_min"]))
        green_ratio = float(gm.sum()) / gm.size
    return dict(spark_ratio=round(spark_ratio, 4), green_ratio=round(green_ratio, 4),
                aspect=round(aspect, 3))


def decide(metrics, has_det, cfg=CONFIG):
    """thứ tự: green (xác tan mạnh nhất) → spark → đổ-ngang → CLEAN/NONE."""
    if metrics["green_ratio"] >= cfg["corpse_green_ratio"]:
        return "CORPSE"
    if metrics["spark_ratio"] >= cfg["spark_ratio"]:
        return "HIT_SPARK"
    if has_det and metrics["aspect"] >= cfg["fallen_aspect"]:
        return "CORPSE"
    return "CLEAN" if has_det else "NONE"


def largest_green_blob(img, cfg=CONFIG):
    """(area_px, bbox|None) của blob green LỚN NHẤT toàn frame. Dùng cho: negative
    (xác-tan-không-còn-địch) + seed vị-trí xác cho rewind (tualai_harvest)."""
    import cv2, numpy as np
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    gm = ((hsv[:, :, 0] >= cfg["green_h_lo"]) & (hsv[:, :, 0] <= cfg["green_h_hi"]) &
          (hsv[:, :, 1] >= cfg["green_s_min"]) & (hsv[:, :, 2] >= cfg["green_v_min"])
          ).astype(np.uint8)
    if gm.sum() == 0:
        return 0, None
    n, _, stats, _ = cv2.connectedComponentsWithStats(gm, connectivity=8)
    if n <= 1:
        return 0, None
    i = 1 + int(stats[1:, cv2.CC_STAT_AREA].argmax())
    x, y, w, h, area = (int(stats[i, k]) for k in range(5))
    return int(area), (x, y, x + w, y + h)


def largest_green_blob_px(img, cfg=CONFIG):
    return largest_green_blob(img, cfg)[0]


# ---- classify one frame ----------------------------------------------------------------
def classify_frame(img, sess, inp, imgsz, names, enemy, cfg=CONFIG, seed_box=None):
    """Trả dict(tag, conf, box, metrics, n_det, n_head, used_seed).
    seed_box = vùng địch kỳ vọng (từ queue/pool); khi det trượt (xác biến mất) dùng seed
    để vẫn localize được green/aspect → bắt CORPSE."""
    dets, heads = _infer(sess, inp, img, imgsz, names, enemy, cfg)
    focus, conf = None, 0.0
    if dets:
        if seed_box is not None:
            best = max(dets, key=lambda d: iou(d[1], seed_box))
            if iou(best[1], seed_box) >= 0.1:
                focus, conf = best[1], best[0]
        if focus is None:
            best = max(dets, key=lambda d: d[0]); focus, conf = best[1], best[0]
    used_seed = False
    if focus is None:
        if seed_box is None:
            return dict(tag="NONE", conf=0.0, box=None, metrics={}, n_det=0,
                        n_head=len(heads), used_seed=False)
        focus, used_seed = seed_box, True
    metrics = compute_metrics(img, focus, cfg)
    tag = decide(metrics, has_det=bool(dets), cfg=cfg)
    return dict(tag=tag, conf=round(conf, 3), box=[round(v, 1) for v in focus],
                metrics=metrics, n_det=len(dets), n_head=len(heads), used_seed=used_seed)


# ---- frame IO --------------------------------------------------------------------------
def extract_frame(video, t, out):
    """ffmpeg -ss (input seek, chính-xác) — CẤM cv2 POS_MSEC (snap keyframe OBS ~8s)."""
    if os.path.exists(out):
        return True
    subprocess.run(["ffmpeg", "-y", "-ss", f"{t:.3f}", "-i", video, "-frames:v", "1",
                    "-q:v", "2", "-loglevel", "error", out], capture_output=True)
    return os.path.exists(out)


# ---- CLI -------------------------------------------------------------------------------
def _emit(rec, fh):
    line = json.dumps(rec, ensure_ascii=False)
    print(line)
    if fh:
        fh.write(line + "\n")


def run_cli(a):
    import cv2
    cfg = dict(CONFIG)
    seed = [float(v) for v in a.seed_box.split(",")] if a.seed_box else None
    fh = open(a.out, "w", encoding="utf-8") if a.out else None
    sess, inp, imgsz, names, enemy = load_session(cfg)
    if a.frame:
        img = cv2.imread(a.frame)
        if img is None:
            sys.exit(f"cannot read {a.frame}")
        r = classify_frame(img, sess, inp, imgsz, names, enemy, cfg, seed)
        _emit(dict(src=a.frame, **r), fh)
    elif a.video:
        if is_forbidden(a.video):
            sys.exit(f"FORBIDDEN video (SPEC luật cứng): {a.video}")
        times = [float(x) for x in a.times.split(",")] if a.times else []
        scratch = a.scratch or os.path.join(os.environ.get("TEMP", "."), "spark_gate_frames")
        os.makedirs(scratch, exist_ok=True)
        for t in times:
            fp = os.path.join(scratch, f"f_{int(round(t*1000)):09d}.png")
            if not extract_frame(a.video, t, fp):
                _emit(dict(src=a.video, t=t, tag="EXTRACT_FAIL"), fh); continue
            img = cv2.imread(fp)
            r = classify_frame(img, sess, inp, imgsz, names, enemy, cfg, seed)
            _emit(dict(src=os.path.basename(a.video), t=round(t, 3), **r), fh)
    if fh:
        fh.close()
        print(f"[OUT] {a.out}")


def selfcheck():
    """assert heuristic không cần model/video — synthetic HSV patch."""
    import numpy as np
    box = (100, 100, 140, 220)          # w40 h120 (dáng đứng), band nóc = top 42px
    # 1) hot-white đè band nóc → HIT_SPARK
    img = np.full((400, 400, 3), 90, np.uint8)
    img[100:135, 105:135] = 255          # trắng bão hoà trong band nóc
    m = compute_metrics(img, box); assert m["spark_ratio"] > 0.1, m
    assert decide(m, has_det=True) == "HIT_SPARK", (m, "spark")
    # 2) green blob trong box → CORPSE
    img = np.full((400, 400, 3), 90, np.uint8)
    img[110:210, 100:140] = (60, 200, 60)   # BGR xanh-lá đậm
    m = compute_metrics(img, box); assert m["green_ratio"] > 0.05, m
    assert decide(m, has_det=True) == "CORPSE", (m, "green")
    assert largest_green_blob_px(img) >= CONFIG["corpse_min_blob_px"], "blob"
    # 3) VÀNG (viền-địch) KHÔNG được thành green — H~27 < green_h_lo
    img = np.full((400, 400, 3), 90, np.uint8)
    img[110:210, 100:140] = (0, 200, 255)   # BGR vàng
    m = compute_metrics(img, box)
    assert m["green_ratio"] < 0.05, ("vang leak green", m)
    # 4) box đổ-ngang (w>h) + có det → CORPSE
    fallen = (100, 100, 260, 180)           # w160 h80 → aspect 2.0
    mf = compute_metrics(img.copy()*0 + 90, fallen)
    assert decide(mf, has_det=True) == "CORPSE", ("fallen", mf)
    # 5) sạch trơn + có det → CLEAN ; không det + không seed → NONE
    clean = compute_metrics(np.full((400, 400, 3), 90, np.uint8), box)
    assert decide(clean, has_det=True) == "CLEAN", clean
    assert decide(clean, has_det=False) == "NONE", clean
    print("selfcheck OK (spark/corpse/vang-guard/fallen/clean/none)")


def main():
    ap = argparse.ArgumentParser(description="Phân loại frame CLEAN/HIT_SPARK/CORPSE/NONE")
    ap.add_argument("--frame", help="một ảnh")
    ap.add_argument("--video", help="video (D:/AIM/vod dm/*.mp4)")
    ap.add_argument("--times", help="mốc giây phẩy-cách cho --video")
    ap.add_argument("--seed-box", help="x1,y1,x2,y2 vùng địch kỳ vọng (fallback khi det trượt)")
    ap.add_argument("--out", help="ghi jsonl")
    ap.add_argument("--scratch", help="thư mục frame tạm (mặc định trong TEMP)")
    ap.add_argument("--selfcheck", action="store_true")
    ap.add_argument("--dump-config", action="store_true")
    a = ap.parse_args()
    if a.dump_config:
        print(json.dumps(CONFIG, indent=1, ensure_ascii=False)); return
    if a.selfcheck:
        selfcheck(); return
    if not (a.frame or a.video):
        ap.error("cần --frame hoặc --video (hoặc --selfcheck/--dump-config)")
    run_cli(a)


if __name__ == "__main__":
    main()
