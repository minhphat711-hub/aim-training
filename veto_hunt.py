#!/usr/bin/env python3
r"""
veto_hunt.py — ONE-OFF: tim MOI nhan vat trong cua so t103 ~376s (FULL-FRAME, khong crop).
Muc tieu: dinh vi Veto (agent TRANG) ma clip-strip cu (pad 40% quanh box Killjoy) da bo sot.

Chay best.onnx (imgsz/names tu metadata) conf ha 0.10 tren full 1920x1080 -> gom MOI box nguoi
qua cac frame -> ve sheet danh so + hang crop zoom + dump frame de vision tu nhin.

KHONG ghi shard/label. Chi render outputs/agent_coverage/VETO_HUNT_t103_376/.
"""
import argparse, os, sys, subprocess
from pathlib import Path
import numpy as np

sys.path.insert(0, r'D:\AIM\tools')
from agent_harvest import ffmpeg_grab, onnx_infer_all, load_model  # reuse (READ-ONLY helpers)


def grab_frames(video, t0, t1, step, outdir, ffmpeg='ffmpeg'):
    frames = []
    t = t0
    while t <= t1 + 1e-6:
        p = os.path.join(outdir, f'f_{t:.2f}.png')
        if not os.path.exists(p):
            ffmpeg_grab(ffmpeg, video, t, p)
        if os.path.exists(p):
            frames.append((round(t, 2), p))
        t += step
    return frames


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--video', required=True)
    ap.add_argument('--t0', type=float, default=375.0)
    ap.add_argument('--t1', type=float, default=378.0)
    ap.add_argument('--step', type=float, default=0.1)
    ap.add_argument('--conf', type=float, default=0.10)
    ap.add_argument('--onnx', default=r'D:\AIM\best.onnx')
    ap.add_argument('--outdir', default=r'D:\AIM\outputs\agent_coverage\VETO_HUNT_t103_376')
    args = ap.parse_args()

    import cv2
    fdir = os.path.join(args.outdir, 'frames')
    os.makedirs(fdir, exist_ok=True)

    sess, inp_name, imgsz, names, meta = load_model(args.onnx, 'Body,Head')
    print(f'[model] imgsz={imgsz} names={names}', file=sys.stderr)

    frames = grab_frames(args.video, args.t0, args.t1, args.step, fdir)
    print(f'[frames] {len(frames)} grabbed {args.t0}->{args.t1} step {args.step}', file=sys.stderr)

    # per-frame detections (Body class only for "characters"; keep head too for reference)
    rows = []  # (t, path, dets)  dets = list of (cls_id, conf, xyxy)
    for t, p in frames:
        img = cv2.imread(p)
        if img is None:
            continue
        dets = onnx_infer_all(sess, inp_name, img, imgsz, args.conf, 0.5)
        rows.append((t, p, img.shape[1], img.shape[0], dets))

    # print a raw detection table (Body = person-ish) for the log
    print('\n=== DET TABLE (conf>=%.2f, all classes) ===' % args.conf)
    for t, p, W, H, dets in rows:
        bodies = [(c, s, b) for (c, s, b) in dets if c == 0]
        line = f't={t:5.2f}  nBody={len(bodies)}  '
        for c, s, (x1, y1, x2, y2) in sorted(dets, key=lambda d: d[2][0]):
            nm = names[c] if c < len(names) else str(c)
            cx = (x1 + x2) / 2 / W
            line += f'[{nm[:4]} {s:.2f} @x{cx:.2f} ({int(x1)},{int(y1)},{int(x2)},{int(y2)})] '
        print(line)

    # save the dets for later render step
    import json
    detj = os.path.join(args.outdir, 'dets.json')
    with open(detj, 'w', encoding='utf-8') as f:
        json.dump([{'t': t, 'path': p, 'W': W, 'H': H,
                    'dets': [[c, s, list(b)] for (c, s, b) in dets]}
                   for (t, p, W, H, dets) in rows], f, indent=1)
    print(f'\n[dets] -> {detj}', file=sys.stderr)


if __name__ == '__main__':
    main()
