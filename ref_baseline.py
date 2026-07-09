#!/usr/bin/env python3
"""ref_baseline.py — HA-TANG BASELINE THAM-CHIEU (VIDEO-ONLY).

Muc dich: cho MOT VOD tham-chieu (vi du stream/VOD cua mot Radiant Guardian DM), do cac
con-so KHACH-QUAN thuan-video (KHONG can mouse.csv / MouseTester) de lam MOC so-sanh voi
tape cua Phat. VIDEO-ONLY co chu-y: VOD nguoi khac KHONG co telemetry chuot, nen o day
KHONG do dx@shot / phat-dau-giet% / hand-speed — chi do cai video tu no noi ra:
  - deaths        = so lan chet (death_screen.py: VANG HUD-song, khong OCR)
  - kills         = so kill-mark (kill_mark.py chay theo lat 30s, khong --mouse -> hs=None)
  - K/D           = kills / deaths
  - trade%        = ty-le kill co mot death bat-dau <=2s NGAY SAU (bi trade lai ngay sau khi giet)
  - re-death<6s   = so lan chet lai trong <6s ke tu lan chet truoc (bi doi camp / cung mot loi vi-tri)
  - K/D theo phut = nhip kill-death tung phut (rhythm)
  - death-rate H1 vs H2 = mat-do chet nua-dau vs nua-sau tape (tut suc ve cuoi?)
  - (neu --onnx) YOLO placement tai frame moi kill: tam-man cach hop-dich -> nhan directional
    (head/chest/body/off + left/right/high/low). "Luc giet, tam dang o dau tren nguoi dich."

LUAT: day la HA-TANG so-lieu, KHONG verdict/coaching. Chi xuat so + nhan directional tho.
Nhan directional YOLO chi dung khi hop-dich detect duoc; khong detect -> flag, KHONG bia.

Chay chuoi:
  1) death_screen (subprocess skills/flick-path/scripts/death_screen.py) -> death_windows.json
     -> death-start = t0 moi window.
  2) kill_mark full-tape theo lat 30s (subprocess kill_mark.py --start/--end, KHONG --mouse)
     -> gom cac kill @ video t, dedupe theo giay lam tron.
  3) tinh cac metric o tren.
  4) neu --onnx: doc frame tai moi kill, YOLO (onnxruntime, khong torch) -> placement directional.

Xuat: REF_[label].md + REF_[label].json vao --out.

SELF-TEST: chay tren "D:/AIM/vod dm/2026-06-29 13-41-32.mp4" label=selftest_t74;
sanity: deaths~25, kills~14, trade ~3 pha (doi-chieu ground-truth eye-audit da biet).
"""
import argparse
import csv
import json
import math
import os
import re
import subprocess
import sys
import tempfile

# thu-muc scripts flick-path (death_screen.py + kill_mark.py song o day)
_HERE = os.path.dirname(os.path.abspath(__file__))
FLICK_SCRIPTS = os.environ.get(
    "FLICK_SCRIPTS", r"D:/AIM/skills/flick-path/scripts"
)


def resolve_model_meta(sess, names_arg, imgsz_arg, enemy_arg):
    """Metadata = DEFAULT (nhu agent_harvest.load_model): imgsz tu input.shape, names tu
    metadata ONNX neu co (v3b Body/Head vs keremberke enemy). person-class tu chon:
    v3b/jparedesDS->'Body', keremberke->'enemy'. Args = fallback + enemy override. (swap 07-06)"""
    import ast
    inp = sess.get_inputs()[0]
    imgsz = int(inp.shape[-1]) if isinstance(inp.shape[-1], int) else imgsz_arg
    names = None
    meta = sess.get_modelmeta().custom_metadata_map or {}
    if "names" in meta:
        try:
            d = ast.literal_eval(meta["names"]); names = [d[k] for k in sorted(d)]
        except Exception:
            names = None
    if names is None:
        names = [n.strip() for n in names_arg.split(",")]
    low = [n.lower() for n in names]
    enemy = enemy_arg
    if enemy.lower() not in low and "body" in low:
        enemy = names[low.index("body")]
    return names, imgsz, enemy


# ─────────────────────────── helpers video ───────────────────────────
def ffprobe_dur(video):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", video],
        capture_output=True, text=True).stdout.strip()
    try:
        return float(out)
    except ValueError:
        return 0.0


def ffprobe_dims(video):
    """W,H khung hinh (crosshair Valorant o tam = W/2,H/2). (0,0) neu that bai."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "csv=p=0:s=x", video],
        capture_output=True, text=True).stdout.strip()
    try:
        w, h = out.split("x")
        return int(w), int(h)
    except ValueError:
        return 0, 0


# ─────────────────────────── death_screen ───────────────────────────
def run_death_screen(video, out_dir, py=None, start=0.0, end=0.0, extra=None):
    """Chay death_screen.py -> death_windows.json. Tra ve list [t0,t1] (giay video)."""
    py = py or sys.executable
    ds = os.path.join(FLICK_SCRIPTS, "death_screen.py")
    dout = os.path.join(out_dir, "death_screen")
    os.makedirs(dout, exist_ok=True)
    cmd = [py, ds, "--video", video, "--out", dout]
    if start:
        cmd += ["--start", str(start)]
    if end:
        cmd += ["--end", str(end)]
    if extra:
        cmd += list(extra)
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    r = subprocess.run(cmd, capture_output=True, text=True, env=env)
    jpath = os.path.join(dout, "death_windows.json")
    wins = []
    if os.path.exists(jpath):
        try:
            wins = json.load(open(jpath))
        except Exception:
            wins = []
    return wins, r.stdout + r.stderr


# ─────────────────────────── kill_mark theo lat ───────────────────────────
_KILL_RE = re.compile(r"kill @ video\s+([\d.]+)s")


def run_kill_mark_sliced(video, out_dir, py=None, dur=0.0,
                         slice_s=30.0, overlap=1.5, fps=12,
                         per_call_timeout=90, start=0.0, end=0.0, verbose=True):
    """Chay kill_mark.py theo lat slice_s (mac dinh 30s) tren TOAN tape (VIDEO-ONLY: KHONG --mouse).
    Overlap nho de kill roi ranh lat khong bi mat. Gom + dedupe theo giay lam tron (refractory 1.2s
    trong kill_mark da chong double-count trong-lat; day chong double giua-lat)."""
    py = py or sys.executable
    km = os.path.join(FLICK_SCRIPTS, "kill_mark.py")
    if dur <= 0:
        dur = ffprobe_dur(video)
    t_lo = start
    t_hi = end if end > 0 else dur
    kills = []  # list (t_video, banner_white)
    logs = []
    a = t_lo
    n_slices = 0
    while a < t_hi:
        b = min(a + slice_s, t_hi)
        od = tempfile.mkdtemp(prefix="ref_km_")
        try:
            cmd = [py, km, "--video", video, "--start", f"{a:.2f}",
                   "--end", f"{b:.2f}", "--fps", str(fps), "--out", od]
            env = dict(os.environ)
            env["PYTHONUTF8"] = "1"
            try:
                r = subprocess.run(cmd, capture_output=True, text=True,
                                   timeout=per_call_timeout, env=env)
                out = r.stdout + r.stderr
            except subprocess.TimeoutExpired:
                out = f"[TIMEOUT slice {a:.0f}-{b:.0f}]"
            logs.append(out)
            # doc kills_frame_exact.csv truoc (co banner_white), fallback stdout regex
            csvp = os.path.join(od, "kills_frame_exact.csv")
            got = []
            if os.path.exists(csvp):
                try:
                    for row in csv.DictReader(open(csvp)):
                        if not row.get("kill_video_t"):
                            continue
                        bw = (row.get("banner_white") or "").strip()
                        got.append((float(row["kill_video_t"]),
                                    int(float(bw)) if bw else None))
                except Exception:
                    got = []
            if not got:
                got = [(float(x), None) for x in _KILL_RE.findall(out)]
            kills += got
            if verbose and got:
                print(f"  [km] slice {a:.0f}-{b:.0f}s: {len(got)} kill "
                      f"{[round(t, 1) for t, _ in got]}")
        finally:
            import shutil
            shutil.rmtree(od, ignore_errors=True)
        n_slices += 1
        a = b - overlap if b < t_hi else b
    # dedupe theo giay lam tron 1 chu-so; giu ban co banner cao hon
    seen = {}
    for t, bw in sorted(kills, key=lambda z: z[0]):
        rt = round(t, 1)
        # gop cac kill cach nhau <1.2s (refractory) — coi la mot
        merged = False
        for k in list(seen):
            if abs(k - rt) < 1.2:
                if (seen[k][1] or 0) < (bw or 0):
                    seen[k] = (rt, bw)
                merged = True
                break
        if not merged:
            seen[rt] = (rt, bw)
    kt = sorted(v[0] for v in seen.values())
    if verbose:
        print(f"[km] {n_slices} slices -> {len(kt)} kills (deduped)")
    return kt, logs


# ─────────────────────────── frame seek (ffmpeg -ss, frame-exact) ───────────────────────────
def ffmpeg_frame_bgr(video, t):
    """Trich MOT frame @ giay video bang ffmpeg -ss (frame-exact) -> cv2 BGR ndarray.
    Thay cv2 CAP_PROP_POS_MSEC (snap keyframe ~8s tren OBS long-GOP — bug da biet,
    y ho flick-path kill_mark.banner_white). None neu doc that bai."""
    import cv2
    import numpy as np
    raw = subprocess.run(
        ["ffmpeg", "-ss", f"{max(0.0, t):.3f}", "-i", video, "-frames:v", "1",
         "-f", "image2pipe", "-vcodec", "png", "-loglevel", "error", "-"],
        capture_output=True).stdout
    if not raw:
        return None
    arr = np.frombuffer(raw, np.uint8)
    return cv2.imdecode(arr, cv2.IMREAD_COLOR)  # BGR, giong cap.read()


# ─────────────────────────── YOLO placement (ONNX) ───────────────────────────
def _letterbox(img, size, cv2):
    h, w = img.shape[:2]
    s = min(size / w, size / h)
    nw, nh = round(w * s), round(h * s)
    import numpy as np
    r = cv2.resize(img, (nw, nh))
    canvas = np.full((size, size, 3), 114, "uint8")
    px, py = (size - nw) // 2, (size - nh) // 2
    canvas[py:py + nh, px:px + nw] = r
    return canvas, s, px, py


def _onnx_infer(sess, inp_name, img, imgsz, names, enemy_cls, conf_th, nms_th, cv2):
    import numpy as np
    lb, s, px, py = _letterbox(img, imgsz, cv2)
    blob = lb[:, :, ::-1].transpose(2, 0, 1)[None].astype("float32") / 255.0
    out = sess.run(None, {inp_name: blob})[0]
    out = np.squeeze(out, 0)
    if out.shape[0] < out.shape[1]:
        out = out.T
    boxes_xywh = out[:, :4]
    scores_all = out[:, 4:]
    cls_id = scores_all.argmax(1)
    cls_sc = scores_all.max(1)
    keep = cls_sc >= conf_th
    boxes_xywh, cls_id, cls_sc = boxes_xywh[keep], cls_id[keep], cls_sc[keep]
    dets = []
    if len(boxes_xywh):
        xywh = boxes_xywh.copy()
        x1 = xywh[:, 0] - xywh[:, 2] / 2
        y1 = xywh[:, 1] - xywh[:, 3] / 2
        rects = np.stack([x1, y1, xywh[:, 2], xywh[:, 3]], 1).tolist()
        idx = cv2.dnn.NMSBoxes(rects, cls_sc.tolist(), conf_th, nms_th)
        idx = np.array(idx).flatten() if len(idx) else []
        for i in idx:
            cid = int(cls_id[i])
            cn = names[cid] if cid < len(names) else str(cid)
            if cn.lower() != enemy_cls.lower():
                continue
            bx, by, bw, bh = boxes_xywh[i]
            X1 = (bx - bw / 2 - px) / s
            Y1 = (by - bh / 2 - py) / s
            X2 = (bx + bw / 2 - px) / s
            Y2 = (by + bh / 2 - py) / s
            dets.append((float(cls_sc[i]), (float(X1), float(Y1), float(X2), float(Y2))))
    return dets


def placement_label(cx, cy, box, head_frac=0.13):  # 0.13 = khớp train-derive C1 (Phát duyệt 07-06)
    """Nhan directional: tam-man (cx,cy) o dau tren hop-dich (x1,y1,x2,y2).
    vertical: head (dai <=head_frac) / chest (den ~55%) / body / low(qua chan) / high(tren dau)
    horizontal: left / center / right (theo be-rong hop). off = tam ngoai hop."""
    x1, y1, x2, y2 = box
    bw = max(1e-6, x2 - x1)
    bh = max(1e-6, y2 - y1)
    fy = (cy - y1) / bh   # 0=dinh dau, 1=chan
    fx = (cx - x1) / bw   # 0=trai, 1=phai
    on = (x1 <= cx <= x2) and (y1 <= cy <= y2)
    # vertical zone
    if cy < y1:
        vert = "high"
    elif fy <= head_frac:
        vert = "head"
    elif fy <= 0.55:
        vert = "chest"
    elif cy > y2:
        vert = "low"
    else:
        vert = "body"
    # horizontal zone (chi co nghia neu on-body theo chieu doc)
    if cx < x1:
        horiz = "off_left"
    elif cx > x2:
        horiz = "off_right"
    elif fx < 0.38:
        horiz = "left"
    elif fx > 0.62:
        horiz = "right"
    else:
        horiz = "center"
    return {
        "on_body": on,
        "vert": vert,
        "horiz": horiz,
        "fy": round(fy, 3),
        "fx": round(fx, 3),
    }


def yolo_placement_at_kills(video, kill_times, onnx, out_dir, py=None,
                            names="dropped spike,enemy,planted spike,teammate",
                            enemy_class="enemy", imgsz=640, conf=0.15, low_conf=0.25,
                            nms=0.5, head_frac=0.13, dark_thresh=18.0, verbose=True):
    """Doc frame tai moi kill (giay video) -> YOLO -> placement directional. VIDEO-ONLY:
    tam = giua man (crosshair Valorant luon o tam). dx = dist(tam-man, tam-hop)."""
    import cv2
    import numpy as np
    py = py or sys.executable
    try:
        import onnxruntime as ort
        sess = ort.InferenceSession(onnx, providers=["CPUExecutionProvider"])
        inp_name = sess.get_inputs()[0].name
        nm, imgsz, enemy_class = resolve_model_meta(sess, names, imgsz, enemy_class)
    except Exception as e:
        return None, f"onnx_unavailable: {type(e).__name__}: {e}"
    W, H = ffprobe_dims(video)
    cx0, cy0 = W / 2.0, H / 2.0
    framedir = os.path.join(out_dir, "kill_frames")
    os.makedirs(framedir, exist_ok=True)
    rows = []
    for i, tv in enumerate(kill_times):
        r = dict(kill=i, t_video=round(tv, 3), flag=None, conf=None,
                 dx_x=None, dx_y=None, dx_px=None, dx_head_px=None,
                 vert=None, horiz=None, on_body=None, box=None)
        fr = ffmpeg_frame_bgr(video, tv)  # ffmpeg -ss frame-exact (khong POS_MSEC snap-keyframe)
        if fr is None:
            r["flag"] = "read_fail"
            rows.append(r)
            continue
        if fr.mean() < dark_thresh:
            r["flag"] = "dark_frame"
            rows.append(r)
            continue
        cv2.imwrite(os.path.join(framedir, f"kill_{i:03d}_v{tv:08.3f}.jpg"),
                    fr, [cv2.IMWRITE_JPEG_QUALITY, 88])
        dets = _onnx_infer(sess, inp_name, fr, imgsz, nm, enemy_class, conf, nms, cv2)
        if not dets:
            r["flag"] = "no_detection"
            rows.append(r)
            continue
        cf, (x1, y1, x2, y2) = max(dets, key=lambda d: d[0])
        bcx, bcy = (x1 + x2) / 2, (y1 + y2) / 2
        d = math.hypot(bcx - cx0, bcy - cy0)
        head_y = y1 + (y2 - y1) * head_frac
        lab = placement_label(cx0, cy0, (x1, y1, x2, y2), head_frac)
        r.update(flag="low_conf" if cf < low_conf else "ok",
                 conf=round(cf, 3),
                 dx_x=round(bcx - cx0, 1), dx_y=round(bcy - cy0, 1),
                 dx_px=round(d, 1),
                 dx_head_px=round(math.hypot(bcx - cx0, head_y - cy0), 1),
                 vert=lab["vert"], horiz=lab["horiz"], on_body=lab["on_body"],
                 box=[round(v, 1) for v in (x1, y1, x2, y2)])
        rows.append(r)
    if verbose:
        oks = sum(1 for r in rows if r["flag"] in ("ok", "low_conf"))
        print(f"[yolo] placement at {len(rows)} kills -> {oks} detected")
    return rows, "ok"


# ─────────────────────────── metrics ───────────────────────────
def compute_metrics(death_wins, kill_times, dur, trade_s=2.0, redeath_s=6.0):
    """Tinh cac con-so tu death WINDOWS + kill TIMES (deu giay video)."""
    death_starts = sorted(w[0] for w in death_wins)
    deaths = len(death_starts)
    kills = len(kill_times)
    kd = round(kills / deaths, 3) if deaths else None

    # trade%: kill co MOT death bat-dau trong (kill, kill+trade_s]
    traded = 0
    traded_kills = []
    for kt in kill_times:
        if any(kt < ds <= kt + trade_s for ds in death_starts):
            traded += 1
            traded_kills.append(round(kt, 1))
    trade_pct = round(100.0 * traded / kills, 1) if kills else None

    # re-death <redeath_s: death bat-dau trong <redeath_s ke tu death TRUOC
    redeath = 0
    redeath_pairs = []
    for i in range(1, len(death_starts)):
        gap = death_starts[i] - death_starts[i - 1]
        if gap < redeath_s:
            redeath += 1
            redeath_pairs.append((round(death_starts[i - 1], 1),
                                  round(death_starts[i], 1), round(gap, 2)))

    # K/D rhythm theo phut
    minutes = int(math.ceil(dur / 60.0)) if dur else 0
    rhythm = []
    for m in range(minutes):
        lo, hi = m * 60.0, (m + 1) * 60.0
        k = sum(1 for t in kill_times if lo <= t < hi)
        d = sum(1 for t in death_starts if lo <= t < hi)
        rhythm.append({"minute": m, "kills": k, "deaths": d,
                       "kd": round(k / d, 2) if d else (float(k) if k else 0.0)})

    # death-rate H1 vs H2 (mat-do chet nua-dau vs nua-sau)
    half = dur / 2.0 if dur else 0
    d_h1 = sum(1 for t in death_starts if t < half)
    d_h2 = deaths - d_h1
    k_h1 = sum(1 for t in kill_times if t < half)
    k_h2 = kills - k_h1
    # rate = chet / phut cho moi nua
    mins_half = (half / 60.0) if half else 0
    dr_h1 = round(d_h1 / mins_half, 2) if mins_half else None
    dr_h2 = round(d_h2 / mins_half, 2) if mins_half else None

    return {
        "duration_s": round(dur, 1),
        "deaths": deaths,
        "kills": kills,
        "kd": kd,
        "trade_pct": trade_pct,
        "traded_count": traded,
        "traded_kills": traded_kills,
        "trade_window_s": trade_s,
        "redeath_count": redeath,
        "redeath_window_s": redeath_s,
        "redeath_pairs": redeath_pairs,
        "kd_rhythm_per_min": rhythm,
        "half_split": {
            "half_boundary_s": round(half, 1),
            "kills_H1": k_h1, "kills_H2": k_h2,
            "deaths_H1": d_h1, "deaths_H2": d_h2,
            "death_rate_H1_per_min": dr_h1,
            "death_rate_H2_per_min": dr_h2,
        },
    }


def summarize_placement(rows):
    """Tong-hop directional label (chi tren kill detect duoc)."""
    if not rows:
        return None
    det = [r for r in rows if r["flag"] in ("ok", "low_conf")]
    n = len(det)
    if not n:
        return {"n_kills": len(rows), "n_detected": 0,
                "flags": _count_flags(rows)}
    vert = {}
    horiz = {}
    on_body = 0
    dxs = []
    for r in det:
        vert[r["vert"]] = vert.get(r["vert"], 0) + 1
        horiz[r["horiz"]] = horiz.get(r["horiz"], 0) + 1
        on_body += 1 if r["on_body"] else 0
        if r["dx_px"] is not None:
            dxs.append(r["dx_px"])
    import numpy as np
    return {
        "n_kills": len(rows),
        "n_detected": n,
        "on_body_pct": round(100.0 * on_body / n, 1),
        "vert_dist": vert,
        "horiz_dist": horiz,
        "dx_px_median": round(float(np.median(dxs)), 1) if dxs else None,
        "dx_px_p90": round(float(np.percentile(dxs, 90)), 1) if dxs else None,
        "flags": _count_flags(rows),
    }


def _count_flags(rows):
    f = {}
    for r in rows:
        f[r["flag"]] = f.get(r["flag"], 0) + 1
    return f


# ─────────────────────────── output ───────────────────────────
def write_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)


def write_md(path, label, video, m, plc, death_wins, kill_times, notes):
    L = []
    L.append(f"# REF baseline — {label}")
    L.append("")
    L.append(f"- Video: `{video}`")
    L.append(f"- Nguon: VIDEO-ONLY (khong mouse.csv) — chi do cai video tu no noi ra.")
    L.append(f"- Thoi-luong: {m['duration_s']}s ({m['duration_s'] / 60:.1f} phut)")
    L.append("")
    L.append("## Con-so khach-quan")
    L.append("")
    L.append("| metric | value |")
    L.append("|---|---|")
    L.append(f"| deaths | {m['deaths']} |")
    L.append(f"| kills | {m['kills']} |")
    L.append(f"| K/D | {m['kd']} |")
    L.append(f"| trade% (death <= {m['trade_window_s']}s sau kill) | "
             f"{m['trade_pct']}% ({m['traded_count']} pha) |")
    L.append(f"| re-death < {m['redeath_window_s']}s | {m['redeath_count']} lan |")
    hs = m["half_split"]
    L.append(f"| death-rate H1 vs H2 (chet/phut) | {hs['death_rate_H1_per_min']} "
             f"vs {hs['death_rate_H2_per_min']} |")
    L.append(f"| kills H1 vs H2 | {hs['kills_H1']} vs {hs['kills_H2']} |")
    L.append("")
    if m["traded_kills"]:
        L.append(f"- Traded kills (giay video): {m['traded_kills']}")
    if m["redeath_pairs"]:
        L.append(f"- Re-death pairs (prev, cur, gap_s): {m['redeath_pairs']}")
    L.append("")
    L.append("## K/D rhythm theo phut")
    L.append("")
    L.append("| phut | kills | deaths | K/D |")
    L.append("|---|---|---|---|")
    for r in m["kd_rhythm_per_min"]:
        L.append(f"| {r['minute']} | {r['kills']} | {r['deaths']} | {r['kd']} |")
    L.append("")
    if plc:
        L.append("## YOLO placement tai moi kill (directional, tho)")
        L.append("")
        if plc.get("n_detected", 0) == 0:
            L.append(f"- Khong detect duoc hop-dich o kill nao ({plc.get('flags')}).")
        else:
            L.append(f"- Detected {plc['n_detected']}/{plc['n_kills']} kill.")
            L.append(f"- on-body (tam trong hop luc giet): {plc['on_body_pct']}%")
            L.append(f"- vertical zone (dinh->chan): {plc['vert_dist']}")
            L.append(f"- horizontal zone: {plc['horiz_dist']}")
            L.append(f"- dx tam->tam-hop (px): median {plc['dx_px_median']}, "
                     f"p90 {plc['dx_px_p90']}")
            L.append(f"- flags: {plc['flags']}")
        L.append("")
        L.append("> Placement = tam-man o dau tren nguoi dich LUC KILL-MARK hien "
                 "(khong phai luc bop viec-dau-tien; VIDEO-ONLY khong co telemetry chuot "
                 "de xac dinh phat-opener).")
        L.append("")
    L.append("## Death windows (giay video)")
    L.append("")
    L.append(f"- {len(death_wins)} window: "
             f"{[[round(a, 1), round(b, 1)] for a, b in death_wins]}")
    L.append("")
    L.append("## Kill times (giay video)")
    L.append("")
    L.append(f"- {len(kill_times)} kill: {[round(t, 1) for t in kill_times]}")
    L.append("")
    if notes:
        L.append("## Ghi-chu")
        L.append("")
        for n in notes:
            L.append(f"- {n}")
        L.append("")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L))


# ─────────────────────────── main ───────────────────────────
def build(video, label, out_dir, onnx=None, py=None, slice_s=30.0,
          fps=12, start=0.0, end=0.0, trade_s=2.0, redeath_s=6.0,
          km_timeout=90, head_frac=0.13, names=None, enemy_class="enemy",
          verbose=True):
    py = py or sys.executable
    os.makedirs(out_dir, exist_ok=True)
    dur = ffprobe_dur(video)
    if end > 0:
        dur = min(dur, end)
    notes = []
    if verbose:
        print(f"== ref_baseline: {label} | {video} | dur {dur:.1f}s ==")

    # 1) deaths
    death_wins, ds_log = run_death_screen(video, out_dir, py, start, end)
    if verbose:
        print(f"[death] {len(death_wins)} windows")
    if not death_wins:
        notes.append("death_screen tra 0 window — kiem tra ROI HUD (--hp-roi/--ammo-roi) "
                     "co khop layout VOD tham-chieu khong.")

    # 2) kills
    kill_times, km_logs = run_kill_mark_sliced(
        video, out_dir, py, dur, slice_s=slice_s, fps=fps,
        per_call_timeout=km_timeout, start=start, end=end, verbose=verbose)

    # 3) metrics
    m = compute_metrics(death_wins, kill_times, dur, trade_s, redeath_s)

    # 4) YOLO placement (optional)
    plc = None
    plc_rows = None
    if onnx:
        plc_rows, plc_status = yolo_placement_at_kills(
            video, kill_times, onnx, out_dir, py,
            names=names or "dropped spike,enemy,planted spike,teammate",
            enemy_class=enemy_class, head_frac=head_frac, verbose=verbose)
        if plc_rows is None:
            notes.append(f"YOLO placement bo qua: {plc_status}")
        else:
            plc = summarize_placement(plc_rows)

    # write logs
    with open(os.path.join(out_dir, f"REF_{label}_run.log"), "w",
              encoding="utf-8") as f:
        f.write("=== death_screen ===\n" + ds_log + "\n")
        f.write("=== kill_mark slices ===\n" + "\n---\n".join(km_logs))

    result = {
        "label": label,
        "video": video,
        "source": "VIDEO-ONLY (no mouse telemetry)",
        "metrics": m,
        "placement": plc,
        "placement_rows": plc_rows,
        "death_windows": death_wins,
        "kill_times": kill_times,
        "notes": notes,
        "params": {
            "slice_s": slice_s, "km_fps": fps, "trade_s": trade_s,
            "redeath_s": redeath_s, "onnx": onnx, "head_frac": head_frac,
        },
    }
    jpath = os.path.join(out_dir, f"REF_{label}.json")
    mpath = os.path.join(out_dir, f"REF_{label}.md")
    write_json(jpath, result)
    write_md(mpath, label, video, m, plc, death_wins, kill_times, notes)
    if verbose:
        print(f"-> {mpath}")
        print(f"-> {jpath}")
    return result


def main():
    ap = argparse.ArgumentParser(
        description="Ha-tang baseline tham-chieu VIDEO-ONLY (deaths/kills/K-D/trade/rhythm "
                    "+ YOLO placement) tu mot VOD DM tham-chieu.")
    ap.add_argument("--video", help="duong dan VOD tham-chieu (.mp4) — bat buoc tru khi --selftest")
    ap.add_argument("--label", default=None, help="nhan (mac dinh = ten file)")
    ap.add_argument("--onnx", default=None, help="D:/AIM/best.onnx -> YOLO placement tai moi kill")
    ap.add_argument("--out", default=r"D:/AIM/outputs/ref", help="thu-muc xuat REF_*.md/.json")
    ap.add_argument("--python", dest="py", default=None,
                    help="python cho subprocess (mac dinh = python dang chay)")
    ap.add_argument("--slice-s", dest="slice_s", type=float, default=30.0,
                    help="do dai lat kill_mark (giay)")
    ap.add_argument("--fps", type=float, default=12, help="fps scan kill_mark")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float, default=0.0)
    ap.add_argument("--trade-s", dest="trade_s", type=float, default=2.0,
                    help="cua-so trade sau kill (giay)")
    ap.add_argument("--redeath-s", dest="redeath_s", type=float, default=6.0,
                    help="cua-so re-death (giay)")
    ap.add_argument("--km-timeout", dest="km_timeout", type=int, default=90,
                    help="timeout moi lat kill_mark (giay)")
    ap.add_argument("--head-frac", dest="head_frac", type=float, default=0.13)  # 0.13 = khớp train-derive C1 (Phát duyệt 07-06)
    ap.add_argument("--names", default=None,
                    help="class order .onnx (mac dinh keremberke valorant)")
    ap.add_argument("--enemy-class", dest="enemy_class", default="enemy")
    ap.add_argument("--selftest", action="store_true",
                    help="chay self-test tren tape74 va doi-chieu sanity")
    a = ap.parse_args()

    if a.selftest:
        return selftest()

    if not a.video:
        ap.error("--video la bat buoc (tru khi --selftest)")
    label = a.label or os.path.splitext(os.path.basename(a.video))[0].replace(" ", "_")
    build(a.video, label, a.out, onnx=a.onnx, py=a.py, slice_s=a.slice_s,
          fps=a.fps, start=a.start, end=a.end, trade_s=a.trade_s,
          redeath_s=a.redeath_s, km_timeout=a.km_timeout, head_frac=a.head_frac,
          names=a.names, enemy_class=a.enemy_class)


def selftest():
    """SELF-TEST: tape74 (co ground-truth eye-audit: deaths~25, kills~14, trade ~3 pha).
    VIDEO-ONLY nen chay khong mouse; doi-chieu sanity (khong ep chinh-xac tuyet-doi)."""
    video = r"D:/AIM/vod dm/2026-06-29 13-41-32.mp4"
    out = r"D:/AIM/outputs/ref"
    onnx = r"D:/AIM/best.onnx"
    if not os.path.exists(video):
        print(f"SELFTEST SKIP: khong thay video {video}")
        return
    print("=== SELF-TEST tape74 (selftest_t74) ===")
    r = build(video, "selftest_t74", out, onnx=onnx if os.path.exists(onnx) else None)
    m = r["metrics"]
    print("\n--- SANITY CHECK (ground-truth: deaths~25, kills~14, trade ~3) ---")
    checks = []
    checks.append(("deaths", m["deaths"], 20, 30))
    checks.append(("kills", m["kills"], 9, 20))
    checks.append(("trade_count", m["traded_count"], 1, 8))
    ok_all = True
    for name, val, lo, hi in checks:
        ok = lo <= val <= hi
        ok_all = ok_all and ok
        print(f"  [{'PASS' if ok else 'WARN'}] {name} = {val}  (expect {lo}..{hi})")
    print(f"\nSELF-TEST {'PASS' if ok_all else 'PARTIAL — xem WARN'}: "
          f"deaths={m['deaths']} kills={m['kills']} K/D={m['kd']} "
          f"trade={m['trade_pct']}% ({m['traded_count']} pha)")
    return r


if __name__ == "__main__":
    main()
