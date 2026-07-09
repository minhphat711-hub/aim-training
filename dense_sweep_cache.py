#!/usr/bin/env python3
"""
dense_sweep_cache.py — SWEEP NỀN toàn kho DM @1fps, dump per-tape detection cache.

MỤC ĐÍCH (chạy hàng giờ cho CPU cháy liên tục — lệnh Phát: CPU không được rảnh):
  Với MỖI tape DM (trừ EXAM/VAL), decode @1fps (cv2 grab tuần tự, KHÔNG POS_MSEC-seek
  vì seek snap keyframe OBS ~8s — bài học spectate_gate), infer best.onnx (CPUExecutionProvider,
  imgsz/names đọc metadata, conf 0.10 = thấp để bắt cả low-conf cho mining) →
  outputs/dense_cache/<tag>_dets.jsonl (mỗi dòng = 1 frame: frame_t + boxes xyxy+conf+cls).

GIÁ TRỊ CACHE:
  (a) mine điểm-mù / địch-xa scale-lớn: quét thấp conf 0.10 giữ box mờ để đào-vàng sau.
  (b) v34 sáng mai chạy LẠI cùng lưới (dense_sweep_cache --onnx <v34>) → diff recall
      toàn kho v33r↔v34 con-theo-con (cùng frame_t, cùng grid 1fps).
  (c) nguồn re-box / harvest sau này khỏi decode lại video (10.9GB) — đọc jsonl.

RESUMABLE: tape có jsonl kết bằng dòng cuối "__DONE__" thì SKIP. Dở-dang (crash/kill)
  → xóa jsonl chưa __DONE__ rồi chạy lại (tape đó redo từ đầu — 1fps rẻ, không cần
  resume giữa-tape). ponytail: resume ở mức tape, không mức frame — 1fps/tape ~vài phút.

CHẠY:
  python dense_sweep_cache.py                 # toàn kho, resume
  python dense_sweep_cache.py --tape <name>   # 1 tape (verify)
  python dense_sweep_cache.py --onnx <v34>    # sweep lại bằng model khác (diff recall)
Priority BelowNormal + threads = max(4, cores-4) set qua Start-Process bên ngoài / tự set.
"""
import argparse, json, os, sys, time, glob

VOD_DIR = r"D:\AIM\vod dm"
OUT_DIR = r"D:\AIM\outputs\dense_cache"
ONNX = r"D:\AIM\best.onnx"
LOG = os.path.join(OUT_DIR, "dense_sweep.log")
# EXAM/VAL tapes — LOẠI khỏi sweep (CLAUDE.md + lệnh: t101/t102)
EXCLUDE = {"2026-07-04 16-52-54.mp4", "2026-07-04 17-05-00.mp4",
           "2026-07-08 15-29-58.mp4", "2026-07-08 15-36-10.mp4"}  # +2 EXAM_ONLY Phat 07-08

# Reuse ONNX helpers từ yolo_dx (KHÔNG đẻ lại letterbox/infer/metadata) — port đã tin.
sys.path.insert(0, r"D:\AIM\skills\yolo-dx\scripts")
from yolo_dx import onnx_infer, resolve_model_meta  # noqa: E402


def tag_of(fname):
    # "2026-07-06 00-26-19.mp4" -> "dm20260706_002619"
    stem = os.path.splitext(fname)[0]
    return "dm" + stem.replace("-", "").replace(" ", "_")


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def is_done(jsonl):
    """jsonl hoàn chỉnh = tồn tại + dòng cuối là {"__DONE__":...}."""
    if not os.path.exists(jsonl) or os.path.getsize(jsonl) == 0:
        return False
    with open(jsonl, "rb") as f:
        try:
            f.seek(-200, os.SEEK_END)
        except OSError:
            f.seek(0)
        last = f.read().splitlines()
    return bool(last) and last[-1].strip().startswith(b'{"__DONE__"')


def sweep_tape(sess, inp_name, imgsz, names, enemy, head_cls, video, jsonl, fps=1.0):
    import cv2
    cap = cv2.VideoCapture(video)
    if not cap.isOpened():
        log(f"  ERROR open {video}")
        return 0, 0.0
    src_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    step = max(1, round(src_fps / fps))  # grab tuần tự mỗi `step` frame ~= 1fps
    t0 = time.time()
    n_frames = 0
    n_box = 0
    idx = 0
    tmp = jsonl + ".part"
    with open(tmp, "w", encoding="utf-8") as out:
        while True:
            ok = cap.grab()
            if not ok:
                break
            if idx % step == 0:
                ok, fr = cap.retrieve()
                if not ok:
                    break
                frame_t = idx / src_fps
                dets, head = onnx_infer(
                    sess, inp_name, fr, imgsz, names, enemy, 0.10, 0.45, extra_cls=head_cls
                )
                boxes = []
                for conf, (x1, y1, x2, y2) in dets:
                    boxes.append([round(x1, 1), round(y1, 1), round(x2, 1), round(y2, 1),
                                  round(conf, 3), 0])  # cls 0 = Body/enemy
                for conf, (x1, y1, x2, y2) in head:
                    boxes.append([round(x1, 1), round(y1, 1), round(x2, 1), round(y2, 1),
                                  round(conf, 3), 1])  # cls 1 = Head
                out.write(json.dumps({"t": round(frame_t, 3), "b": boxes}) + "\n")
                n_frames += 1
                n_box += len(boxes)
                if n_frames % 120 == 0:
                    el = time.time() - t0
                    log(f"  {os.path.basename(video)} {n_frames}fr {n_box}box "
                        f"{n_frames/el:.1f}fr/s")
            idx += 1
        out.write(json.dumps({"__DONE__": True, "frames": n_frames, "boxes": n_box,
                              "src_fps": round(src_fps, 3), "step": step}) + "\n")
    cap.release()
    os.replace(tmp, jsonl)  # atomic: chỉ đổi tên khi __DONE__ đã ghi
    return n_frames, time.time() - t0


def main():
    # ponytail: rebind module globals OUT_DIR/LOG so log() + jsonl paths follow --out-dir
    global OUT_DIR, LOG
    ap = argparse.ArgumentParser()
    ap.add_argument("--onnx", default=ONNX)
    ap.add_argument("--out-dir", default=OUT_DIR, help="thư mục cache (default outputs/dense_cache)")
    ap.add_argument("--tape", default=None, help="chạy 1 tape (basename .mp4)")
    ap.add_argument("--fps", type=float, default=1.0)
    args = ap.parse_args()

    OUT_DIR = args.out_dir
    LOG = os.path.join(OUT_DIR, "dense_sweep.log")
    os.makedirs(OUT_DIR, exist_ok=True)
    import onnxruntime as ort

    so = ort.SessionOptions()
    cores = os.cpu_count() or 8
    so.intra_op_num_threads = max(4, cores - 4)  # để dành 4 core cho GPU-train dataloader
    sess = ort.InferenceSession(args.onnx, sess_options=so, providers=["CPUExecutionProvider"])
    inp_name = sess.get_inputs()[0].name
    names, imgsz, enemy = resolve_model_meta(sess, None, None, None)
    low = [n.lower() for n in names]
    head_cls = names[low.index("head")] if "head" in low else None
    log(f"START onnx={os.path.basename(args.onnx)} imgsz={imgsz} names={names} "
        f"enemy={enemy} head={head_cls} threads={so.intra_op_num_threads} fps={args.fps}")

    if args.tape:
        tapes = [args.tape]
    else:
        tapes = sorted(f for f in os.listdir(VOD_DIR)
                       if f.endswith(".mp4") and f not in EXCLUDE)
    log(f"tapes queued: {len(tapes)}")

    grand_fr = 0
    grand_s = 0.0
    for i, fname in enumerate(tapes, 1):
        video = os.path.join(VOD_DIR, fname)
        jsonl = os.path.join(OUT_DIR, tag_of(fname) + "_dets.jsonl")
        if is_done(jsonl):
            log(f"[{i}/{len(tapes)}] SKIP done {fname}")
            continue
        log(f"[{i}/{len(tapes)}] SWEEP {fname}")
        n, sec = sweep_tape(sess, inp_name, imgsz, names, enemy, head_cls, video, jsonl, args.fps)
        grand_fr += n
        grand_s += sec
        rate = n / sec if sec else 0
        remaining = len(tapes) - i
        avg = grand_s / max(1, i)
        log(f"[{i}/{len(tapes)}] DONE {fname} {n}fr {sec:.0f}s {rate:.1f}fr/s "
            f"| ETA ~{remaining*avg/60:.0f}min ({remaining} tapes left)")
    log(f"ALL DONE {grand_fr}fr {grand_s/60:.1f}min total "
        f"{grand_fr/grand_s if grand_s else 0:.1f}fr/s avg")


if __name__ == "__main__":
    main()
