#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
audit_strip.py — Kiểm toán TẦNG-1 bằng máy (zero-LLM) cho hợp đồng phủ-sóng.
                 (docs/HAI_SESSION.md #5) — thay agent-auditor đắt tiền bằng script
                 trong trường-hợp-thường.

MỤC ĐÍCH
--------
Một run TẦNG-1 lưu 1 proof-strip: n frame trích từ VOD tại các timestamp,
kèm proof_manifest.json ghi (timestamp -> ảnh thợ đã lưu). Script này CHỌN n mốc,
TRÍCH LẠI frame từ VOD tại đúng timestamp bằng cv2, rồi SO với ảnh thợ đã lưu
(downscale grayscale + mean-abs-diff, có dung sai ±k frame cho lệch-một-frame).
KHỚP/LỆCH per mốc → verdict AUDIT-T1 PASS / FAIL.

Đây là kiểm-CHỨNG-THẬT (re-extract từ nguồn), KHÔNG phải LLM đọc ảnh: nếu thợ
bịa/ghi sai frame vào proof-strip, diff sẽ nổ.

ENV (Windows)
-------------
- PYTHONUTF8=1 BẮT BUỘC khi chạy trên Windows (output có ký-tự-Việt/box) —
  thiếu → UnicodeEncodeError charmap cp1252. Prefix:
      $env:PYTHONUTF8=1; & "D:\\AIM\\.venv\\Scripts\\python.exe" tools\\audit_strip.py ...
- Zero dep mới: chỉ cv2 + numpy (sẵn trong venv).

CLI
---
  audit_strip.py --run-dir <dir> --video <mp4>
                 [--n 4] [--seed auto|<int>] [--thresh 12.0]
                 [--data <DATA_*.md>] [--offset-test <sec>] [--verbose]

  --run-dir      : thư mục run TẦNG-1 (chứa proof_strip/proof_manifest.json)
  --video        : VOD .mp4 nguồn. Nếu bỏ, thử đọc từ manifest ("video"/"vod").
  --n            : số mốc kiểm (mặc định 4). >= số frame trong manifest → kiểm hết.
  --seed         : "auto" (mặc định) = seed từ mtime file manifest (deterministic
                   theo file, đổi khi proof-strip đổi); hoặc số nguyên cố định.
  --thresh       : ngưỡng mean-abs-diff (0..255 grayscale) coi là KHỚP. Mặc định 12.0.
  --data         : (optional) DATA_*.md tương ứng — REGEX tìm dòng tam-nguồn/max-gap,
                   CHỈ in cảnh báo (không parse sâu, không đổi verdict).
  --offset-test  : (debug/negative-test) cộng thêm N giây vào MỌI timestamp khi
                   re-extract → cố tình lệch → PHẢI FAIL. Chỉ để test.
  --verbose      : in chi tiết per-mốc.

EXIT CODE
---------
  0 = AUDIT-T1 PASS
  2 = AUDIT-T1 FAIL (kèm mốc nào, diff bao nhiêu)
  3 = lỗi input (thiếu manifest/video/không trích được frame)
"""
import argparse
import json
import os
import random
import sys

import cv2
import numpy as np

# --- kích thước downscale khi so (đủ nhỏ để bỏ nhiễu nén JPEG, đủ lớn giữ cấu trúc) ---
DS_W, DS_H = 160, 90          # 16:9 thu nhỏ
NEIGHBOR_FRAMES = 1           # dung sai lệch ±1 frame (lấy min-diff qua các frame lân cận)


def log(msg):
    print(msg, flush=True)


def load_manifest(run_dir):
    """Tìm + đọc proof_manifest.json. Trả (manifest_dict, proof_dir, manifest_path)."""
    cand = [
        os.path.join(run_dir, "proof_strip", "proof_manifest.json"),
        os.path.join(run_dir, "proof_manifest.json"),
    ]
    for p in cand:
        if os.path.isfile(p):
            with open(p, "r", encoding="utf-8") as f:
                return json.load(f), os.path.dirname(p), p
    return None, None, None


def get_frame_entries(manifest):
    """Chuẩn hoá về list (idx, t_s, file_basename). Handle cả 2 format manifest (t82/t78)."""
    out = []
    for e in manifest.get("frames", []):
        # timestamp: t82 dùng 't_video_s', t78 dùng 't_s'
        t = e.get("t_video_s", e.get("t_s", e.get("t")))
        f = e.get("file")
        idx = e.get("idx")
        if t is None or f is None:
            continue
        out.append({"idx": idx, "t_s": float(t), "file": f})
    return out


def resolve_image_path(file_field, proof_dir):
    """file trong manifest có thể là absolute (t78) hoặc basename (t82)."""
    if os.path.isabs(file_field) and os.path.isfile(file_field):
        return file_field
    p = os.path.join(proof_dir, os.path.basename(file_field))
    return p


def resolve_video(manifest, cli_video, run_dir):
    """Ưu tiên --video; else đọc 'video'/'vod' từ manifest (basename → join VOD dir nếu cần)."""
    if cli_video:
        return cli_video
    v = manifest.get("video") or manifest.get("vod")
    if not v:
        return None
    if os.path.isfile(v):
        return v
    # basename (format t82): thử vài thư mục VOD quen thuộc
    base = os.path.basename(v)
    for d in [
        os.path.dirname(run_dir),
        r"D:\AIM\VOD aimlabs",
        r"D:\AIM\vod dm",
        run_dir,
    ]:
        cand = os.path.join(d, base)
        if os.path.isfile(cand):
            return cand
    return v  # trả về nguyên trạng để báo lỗi rõ ở chỗ mở


def extract_frame(cap, fps, t_s):
    """Trích 1 frame BGR tại timestamp t_s (giây). Trả None nếu fail."""
    fno = int(round(t_s * fps))
    cap.set(cv2.CAP_PROP_POS_FRAMES, fno)
    ok, frame = cap.read()
    if not ok or frame is None:
        # fallback: seek bằng msec
        cap.set(cv2.CAP_PROP_POS_MSEC, t_s * 1000.0)
        ok, frame = cap.read()
        if not ok or frame is None:
            return None, fno
    return frame, fno


def to_small_gray(img):
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return cv2.resize(g, (DS_W, DS_H), interpolation=cv2.INTER_AREA).astype(np.float32)


def mad(a, b):
    return float(np.mean(np.abs(a - b)))


def audit_one(cap, fps, t_s, stored_path, thresh, offset_test):
    """
    So frame VOD (re-extract tại t_s+offset) với ảnh thợ lưu.
    Dung sai ±NEIGHBOR_FRAMES: lấy MIN diff qua các frame lân cận → tha lệch-một-frame.
    Trả dict kết quả.
    """
    stored = cv2.imread(stored_path)
    res = {"t_s": t_s, "stored": stored_path, "ok": False, "diff": None, "note": ""}
    if stored is None:
        res["note"] = "KHÔNG đọc được ảnh thợ lưu"
        return res
    stored_g = to_small_gray(stored)

    t_eff = t_s + (offset_test or 0.0)
    best = None
    for df in range(-NEIGHBOR_FRAMES, NEIGHBOR_FRAMES + 1):
        tt = t_eff + df / fps
        if tt < 0:
            continue
        frame, fno = extract_frame(cap, fps, tt)
        if frame is None:
            continue
        d = mad(to_small_gray(frame), stored_g)
        if best is None or d < best:
            best = d
    if best is None:
        res["note"] = "KHÔNG trích được frame VOD tại timestamp"
        return res
    res["diff"] = best
    res["ok"] = best <= thresh
    return res


def regex_data_check(data_path):
    """CHỈ REGEX + in cảnh báo. Không parse sâu, không đổi verdict."""
    import re
    if not data_path or not os.path.isfile(data_path):
        log("  [DATA] (không cấp --data hoặc file không tồn tại — bỏ qua)")
        return
    pat = re.compile(r"(tam.?ngu[oồ]n|3\s*ngu[oồ]n|tri.?source|max.?gap|max-gap)", re.IGNORECASE)
    hits = []
    with open(data_path, "r", encoding="utf-8", errors="replace") as f:
        for i, line in enumerate(f, 1):
            if pat.search(line):
                hits.append((i, line.strip()))
    if not hits:
        log("  [DATA] ⚠ KHÔNG tìm thấy dòng tam-nguồn / max-gap trong DATA — kiểm phủ-sóng nên có.")
    else:
        log(f"  [DATA] tìm thấy {len(hits)} dòng tam-nguồn/max-gap (in ≤5):")
        for i, ln in hits[:5]:
            s = ln if len(ln) <= 120 else ln[:117] + "..."
            log(f"    L{i}: {s}")


def main():
    ap = argparse.ArgumentParser(description="Kiểm toán TẦNG-1 (zero-LLM) proof-strip vs VOD.")
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--video", default=None)
    ap.add_argument("--n", type=int, default=4)
    ap.add_argument("--seed", default="auto")
    ap.add_argument("--thresh", type=float, default=12.0)
    ap.add_argument("--data", default=None)
    ap.add_argument("--offset-test", type=float, default=0.0,
                    help="(debug) cộng N giây vào MỌI timestamp → cố ý lệch → PHẢI FAIL")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    log("=" * 66)
    log("AUDIT-T1  ·  kiểm toán TẦNG-1 proof-strip (zero-LLM)")
    log("=" * 66)

    manifest, proof_dir, manifest_path = load_manifest(args.run_dir)
    if manifest is None:
        log(f"[LỖI] không tìm thấy proof_manifest.json trong {args.run_dir}")
        return 3
    log(f"manifest : {manifest_path}")

    entries = get_frame_entries(manifest)
    if not entries:
        log("[LỖI] manifest không có mốc frame nào đọc được.")
        return 3

    video = resolve_video(manifest, args.video, args.run_dir)
    if not video or not os.path.isfile(video):
        log(f"[LỖI] không tìm thấy video: {video!r} (cấp --video)")
        return 3
    log(f"video    : {video}")

    # --- seed ---
    if str(args.seed).lower() == "auto":
        try:
            seed = int(os.path.getmtime(manifest_path))
        except OSError:
            seed = 0
        seed_src = f"auto(mtime={seed})"
    else:
        seed = int(args.seed)
        seed_src = f"fixed({seed})"
    rng = random.Random(seed)

    n = min(args.n, len(entries))
    picked = sorted(rng.sample(entries, n), key=lambda e: e["t_s"])
    log(f"seed     : {seed_src}  · chọn n={n}/{len(entries)} mốc  · thresh={args.thresh}"
        + (f"  · OFFSET-TEST=+{args.offset_test}s" if args.offset_test else ""))
    log("-" * 66)

    cap = cv2.VideoCapture(video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
    if fps <= 0:
        fps = 120.0  # fallback hợp lý cho các VOD AimLab 120fps
        log(f"[cảnh báo] FPS không đọc được, dùng fallback {fps}")

    results = []
    for e in picked:
        stored_path = resolve_image_path(e["file"], proof_dir)
        r = audit_one(cap, fps, e["t_s"], stored_path, args.thresh, args.offset_test)
        r["idx"] = e["idx"]
        results.append(r)
        tag = "KHỚP" if r["ok"] else "LỆCH"
        diff_s = "n/a" if r["diff"] is None else f"{r['diff']:.2f}"
        line = f"  mốc idx={e.get('idx')}  t={e['t_s']:8.2f}s  diff={diff_s:>7}  → {tag}"
        if r["note"]:
            line += f"   ({r['note']})"
        log(line)
        if args.verbose:
            log(f"        stored={stored_path}")
    cap.release()

    log("-" * 66)
    # DATA regex check (không đổi verdict)
    regex_data_check(args.data)
    log("-" * 66)

    fails = [r for r in results if not r["ok"]]
    n_ok = len(results) - len(fails)
    if not fails:
        log(f"VERDICT: AUDIT-T1 PASS   ({n_ok}/{len(results)} mốc KHỚP, thresh={args.thresh})")
        log("=" * 66)
        return 0
    else:
        log(f"VERDICT: AUDIT-T1 FAIL   ({n_ok}/{len(results)} KHỚP · {len(fails)} LỆCH)")
        for r in fails:
            diff_s = "n/a" if r["diff"] is None else f"{r['diff']:.2f}"
            log(f"   ✗ idx={r.get('idx')} t={r['t_s']:.2f}s diff={diff_s} (>{args.thresh})"
                + (f"  {r['note']}" if r["note"] else ""))
        log("=" * 66)
        return 2


if __name__ == "__main__":
    sys.exit(main())
