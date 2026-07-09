#!/usr/bin/env python3
r"""
demo_tracking_curve.py — BẰNG CHỨNG SỐNG cho neo-ĐỘNG: vẽ đường cong error(t) tâm-màn→đầu địch
  của MỘT duel đẹp (track dài, ít interp) + filmstrip 8 frame có box. Ăn output track_assoc.py.

MỤC ĐÍCH (VIỆC-3, nền cho flick/micro/tracking/click tâm→đầu):
  track_assoc = quỹ-đạo địch (head(t)/body(t) qua frame 120fps). Ở đây neo TĨNH = crosshair
  Valorant = TÂM MÀN HÌNH (960,540) — KHÔNG cần chuột. error(t) = |tâm-màn − tâm-head(t)| cho
  thấy tâm hội-tụ về đầu địch thế nào qua pha peek→kill. Đây là demo NĂNG-LỰC pipeline, KHÔNG
  phải verdict aim (1 duel không kết-luận tay người — đọc CHIỀU).

CHỌN DUEL: mặc-định auto = track DÀI nhất (tie-break ít interp) → gán KILL gần nhất (từ
  --kills-file, mặc-định kills.txt t103). Ép tay: --track N --kill 7.04.

DECODE filmstrip (lệ dense_sweep — KHÔNG POS_MSEC seek): cv2 grab TUẦN TỰ từ frame 0, chỉ
  retrieve 8 frame cần → deterministic. Crop chung 1 khung (union box + tâm-màn + lề) cho cả 8.

VẼ (matplotlib, atomic .part.png→replace):
  - Panel trên: error(t) px theo giây-tương-đối-kill; vạch KILL t=0; điểm det đặc / derive rỗng;
    vùng interp tô nhạt; chú-thích min-error.
  - Panel dưới: 8 frame đều nhau, box body(vàng)/head(det=lam, derive=tím-đứt) + chấm tâm-màn(đỏ +).
  Caption đủ: tape · kill · track · model v33r · CPU-EP.

VÍ DỤ:
  $env:PYTHONUTF8=1; & D:\AIM\.venv\Scripts\python.exe D:\AIM\tools\demo_tracking_curve.py `
    --tracks D:\AIM\outputs\dense_duel\dm20260705_205909_tracks.jsonl `
    --video "D:\AIM\vod dm\2026-07-05 20-59-09.mp4" `
    --out   D:\AIM\outputs\dense_duel\DEMO_TRACKING_CURVE.png
  # ép duel:  --track 0 --kill 7.04    ·    self-check (khỏi video/mpl-file):  python demo_tracking_curve.py --demo

Ghi chú: KHÔNG chạy ONNX/GPU (đọc jsonl + đọc frame video cho filmstrip). Head lấy THẲNG từ
  tracks jsonl (đã head_layer-derive ở track_assoc — KHÔNG tính lại, KHÔNG sửa tool cũ).
"""
import argparse, json, math, os, sys

CX, CY = 960.0, 540.0                 # crosshair Valorant = tâm màn 1920x1080
KILLS_T103 = r"D:\AIM\outputs\dm_run_t103\t103\kills.txt"


def load_tracks(path):
    """jsonl track_assoc -> {track_id: [obs sorted frame_idx]}, meta."""
    from collections import defaultdict
    tracks, meta = defaultdict(list), None
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            if d.get("__DONE__"):
                meta = d
                continue
            tracks[d["track_id"]].append(d)
    for obs in tracks.values():
        obs.sort(key=lambda o: o["frame_idx"])
    return dict(tracks), meta


def head_center(o):
    h = o["head"]
    return (h[0] + h[2]) / 2.0, (h[1] + h[3]) / 2.0


def err_px(o):
    hx, hy = head_center(o)
    return math.hypot(hx - CX, hy - CY)


def pick_track(tracks, kills, force_id=None):
    """auto = track dài nhất (tie-break ít interp, rồi id nhỏ); gán kill gần tâm t-range nhất."""
    if force_id is not None:
        tid = force_id
    else:
        tid = min(tracks,
                  key=lambda t: (-len(tracks[t]),
                                 sum(o["interpolated"] for o in tracks[t]), t))
    obs = tracks[tid]
    tmid = (obs[0]["t"] + obs[-1]["t"]) / 2.0
    kill = min(kills, key=lambda k: abs(k - tmid)) if kills else obs[-1]["t"]
    return tid, obs, kill


def crop_box(obs, margin=55):
    """khung crop chung: union mọi box (body+head) + tâm-màn + lề, clamp 1920x1080."""
    xs, ys = [CX], [CY]
    for o in obs:
        xs += [o["body"][0], o["body"][2], o["head"][0], o["head"][2]]
        ys += [o["body"][1], o["body"][3], o["head"][1], o["head"][3]]
    x0 = max(0, int(min(xs) - margin)); x1 = min(1920, int(max(xs) + margin))
    y0 = max(0, int(min(ys) - margin)); y1 = min(1080, int(max(ys) + margin))
    return x0, y0, x1, y1


def grab_frames(video, frame_idxs, crop):
    """grab TUẦN TỰ frame 0..max, retrieve+crop chỉ frame trong frame_idxs (BGR->RGB)."""
    import cv2
    x0, y0, x1, y1 = crop
    want = set(frame_idxs)
    last = max(frame_idxs)
    cap = cv2.VideoCapture(video)
    if not cap.isOpened():
        raise SystemExit(f"không mở được video: {video}")
    out, idx = {}, 0
    while idx <= last:
        if not cap.grab():
            break
        if idx in want:
            ok, fr = cap.retrieve()
            if ok:
                out[idx] = cv2.cvtColor(fr[y0:y1, x0:x1], cv2.COLOR_BGR2RGB)
        idx += 1
    cap.release()
    return out


def render(obs, tid, kill, meta, frames, crop, video, out_path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    import numpy as np

    x0, y0, _, _ = crop
    rel = [o["t"] - kill for o in obs]
    err = [err_px(o) for o in obs]
    det = [o["head_src"] == "det" and not o["interpolated"] for o in obs]
    imin = int(np.argmin(err))

    fig = plt.figure(figsize=(15, 8.2), dpi=110)
    gs = fig.add_gridspec(2, 8, height_ratios=[2.1, 1.0], hspace=0.30, wspace=0.06,
                          left=0.055, right=0.985, top=0.87, bottom=0.065)

    # ── panel trên: error(t) ──────────────────────────────────────────────
    ax = fig.add_subplot(gs[0, :])
    # vùng interp tô nhạt (mỗi điểm interp = 1 dải mảnh quanh rel của nó)
    dt = (rel[-1] - rel[0]) / max(1, len(rel) - 1)
    for o, r in zip(obs, rel):
        if o["interpolated"]:
            ax.axvspan(r - dt / 2, r + dt / 2, color="#d9a441", alpha=0.28, zorder=0)
    ax.plot(rel, err, "-", color="#3b6fb0", lw=1.6, zorder=2)
    dx = [r for r, d in zip(rel, det) if d]
    dy = [e for e, d in zip(err, det) if d]
    ox = [r for r, d in zip(rel, det) if not d]
    oy = [e for e, d in zip(err, det) if not d]
    ax.plot(dx, dy, "o", ms=5, color="#1f4e79", label="head detector-thật", zorder=3)
    ax.plot(ox, oy, "o", ms=6, mfc="none", mec="#b0561f", mew=1.4,
            label="head derive/interp (suy hình-học)", zorder=3)
    ax.axvline(0, color="#c0392b", ls="--", lw=1.8, zorder=1)
    ax.text(0, ax.get_ylim()[1] * 0.97, f"  KILL {kill:.2f}s", color="#c0392b",
            va="top", ha="left", fontsize=10, fontweight="bold")
    ax.annotate(f"min {err[imin]:.0f}px @ {rel[imin]:+.2f}s\n(tâm gần đầu nhất)",
                xy=(rel[imin], err[imin]), xytext=(rel[imin] - 0.02, err[imin] + 32),
                fontsize=9, color="#0b6", ha="right",
                arrowprops=dict(arrowstyle="->", color="#0b6", lw=1.2))
    ax.set_xlabel("giây tương-đối mốc-kill  (t = 0 tại kill)")
    ax.set_ylabel("error = |tâm-màn(960,540) − tâm-head(t)|  (px)")
    ax.set_ylim(0, max(err) * 1.18)
    ax.grid(alpha=0.3)
    ax.legend(loc="upper right", fontsize=8.5, framealpha=0.9)
    ax.set_title("Đường cong tracking: tâm-màn hội-tụ về đầu địch qua pha peek → kill",
                 fontsize=11, pad=6)

    # ── panel dưới: filmstrip 8 frame ─────────────────────────────────────
    strip = sorted(frames)
    for col, fidx in enumerate(strip):
        axf = fig.add_subplot(gs[1, col])
        img = frames[fidx]
        axf.imshow(img)
        o = next(ob for ob in obs if ob["frame_idx"] == fidx)
        b, h = o["body"], o["head"]
        axf.add_patch(Rectangle((b[0] - x0, b[1] - y0), b[2] - b[0], b[3] - b[1],
                                fill=False, ec="#e8d020", lw=1.3))
        hc = "#2fa8e8" if (o["head_src"] == "det" and not o["interpolated"]) else "#c33fd6"
        hls = "-" if (o["head_src"] == "det" and not o["interpolated"]) else (0, (2, 1.5))
        axf.add_patch(Rectangle((h[0] - x0, h[1] - y0), h[2] - h[0], h[3] - h[1],
                                fill=False, ec=hc, lw=1.4, ls=hls))
        axf.plot(CX - x0, CY - y0, "+", color="#e03030", ms=11, mew=2.0)  # tâm màn
        axf.set_xlim(0, img.shape[1]); axf.set_ylim(img.shape[0], 0)
        axf.set_xticks([]); axf.set_yticks([])
        axf.set_title(f"{o['t']-kill:+.2f}s\n{err_px(o):.0f}px", fontsize=8.5,
                      color=("#0b6" if fidx == obs[imin]["frame_idx"] else "#333"))

    n_det = sum(1 for o in obs if o["head_src"] == "det")
    n_interp = sum(1 for o in obs if o["interpolated"])
    cap = (f"DEMO TRACKING-CURVE  ·  tape t103 \"{os.path.basename(video)}\"  ·  "
           f"kill @{kill:.2f}s  ·  track#{tid}: {len(obs)} frame @120fps "
           f"({n_det} head-det / {n_interp} interp)  ·  model v33r Body/Head @1280  ·  CPU-EP\n"
           f"Neo TĨNH tâm-màn (960,540) = crosshair Valorant  —  DEMO NĂNG-LỰC pipeline, "
           f"KHÔNG verdict aim (1 duel không kết-luận tay người · đọc CHIỀU).")
    fig.suptitle(cap, fontsize=9.5, y=0.985, va="top")

    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    tmp = out_path + ".part.png"
    fig.savefig(tmp)
    plt.close(fig)
    os.replace(tmp, out_path)
    return dict(tid=tid, kill=kill, n=len(obs), n_det=n_det, n_interp=n_interp,
                min_err=round(err[imin], 1), min_rel=round(rel[imin], 3),
                err_at_kill=round(err[min(range(len(rel)), key=lambda i: abs(rel[i]))], 1),
                err_first=round(err[0], 1), err_last=round(err[-1], 1),
                crop=list(crop), strip=strip)


def demo():
    """Self-check chọn-track + error + crop trên data tổng-hợp (khỏi video/file). Địch dịch
    trái, đầu tiến về tâm rồi lệch → error đáy giữa; track dài thắng track ngắn."""
    def mk(tid, fi, hx, hy, src="det", interp=False):
        return {"track_id": tid, "frame_idx": fi, "t": fi / 120.0,
                "body": [hx - 20, hy - 10, hx + 20, hy + 150],
                "head": [hx - 12, hy - 12, hx + 12, hy + 12],
                "head_src": src, "interpolated": interp}
    long_t = [mk(0, 100 + i, 1100 - i * 18, 540) for i in range(11)]   # đầu tiến về x=960 quanh i≈8
    short_t = [mk(1, 300 + i, 800, 540) for i in range(4)]
    tracks = {0: long_t, 1: short_t}
    tid, obs, kill = pick_track(tracks, [100 / 120.0 + 0.083])
    assert tid == 0 and len(obs) == 11, (tid, len(obs))             # track dài thắng
    errs = [err_px(o) for o in obs]
    imin = errs.index(min(errs))
    assert 6 <= imin <= 9, imin                                     # đáy gần lúc đầu qua tâm
    assert errs[0] > errs[imin] < errs[-1]                          # hình chữ V
    x0, y0, x1, y1 = crop_box(obs)
    assert x0 <= 960 <= x1 and y0 <= 540 <= y1                      # crop chứa tâm-màn
    # tie-break interp: 2 track cùng dài → chọn ít interp
    a = [mk(5, i, 900, 540) for i in range(6)]
    b = [mk(6, i, 900, 540, interp=(i < 3)) for i in range(6)]
    tid2, _, _ = pick_track({5: a, 6: b}, [])
    assert tid2 == 5, tid2
    print("demo OK")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tracks", help="jsonl của track_assoc.py")
    ap.add_argument("--video", help="tape gốc (cho filmstrip)")
    ap.add_argument("--out", default=None)
    ap.add_argument("--track", type=int, default=None, help="ép track_id (mặc-định auto dài nhất)")
    ap.add_argument("--kill", type=float, default=None, help="ép mốc-kill giây (mặc-định gần nhất)")
    ap.add_argument("--kills-file", default=KILLS_T103, help="file giờ-kill để gán mốc")
    ap.add_argument("--n-strip", type=int, default=8, help="số frame filmstrip")
    ap.add_argument("--demo", action="store_true", help="self-check, khỏi video/file")
    a = ap.parse_args()
    if a.demo:
        demo(); return
    if not a.tracks or not a.video or not a.out:
        ap.error("cần --tracks --video --out (hoặc --demo)")

    tracks, meta = load_tracks(a.tracks)
    kills = []
    if a.kill is not None:
        kills = [a.kill]
    elif os.path.exists(a.kills_file):
        kills = sorted(float(x) for x in open(a.kills_file).read().split())
    tid, obs, kill = pick_track(tracks, kills, a.track)
    if a.kill is not None:
        kill = a.kill

    import numpy as np
    fis = np.linspace(obs[0]["frame_idx"], obs[-1]["frame_idx"], a.n_strip).round().astype(int)
    strip_idx = sorted(set(int(x) for x in fis))
    crop = crop_box(obs)
    print(f"track#{tid} n={len(obs)} kill={kill:.2f} crop={crop} strip={strip_idx}")
    frames = grab_frames(a.video, strip_idx, crop)
    missing = [i for i in strip_idx if i not in frames]
    if missing:
        print(f"[WARN] thiếu frame {missing} (dùng frame có được)", file=sys.stderr)
    stats = render(obs, tid, kill, meta, frames, crop, a.video, a.out)
    print(f"DONE → {a.out}")
    print(json.dumps(stats, ensure_ascii=False))


if __name__ == "__main__":
    main()
