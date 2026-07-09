#!/usr/bin/env python3
"""
dense_duel.py — chấm detector MỌI FRAME (fps gốc VOD) trong các CỬA SỔ DUEL của 1 tape.

MỤC ĐÍCH (nền cho tracking/flick/micro — neo ĐỘNG theo địch):
  dense_sweep_cache = 1fps toàn kho (mining/diff recall). dense_duel = ngược lại: chỉ vài
  cửa-sổ quanh mỗi kill NHƯNG chấm TỪNG frame (t103 = 120fps) → chuỗi box liên-tục trong
  pha bắn = nguyên-liệu tracking (đường tâm↔đầu địch theo thời-gian thật, không nhảy giây).

CỬA SỔ DUEL:
  --killtimes kills.txt (giờ-kill video, cách-trắng/xuống-dòng — CÙNG format guardian_duel/
    windowed_killmark: `float(x) for x in open(f).read().split()`) → mỗi kill → [kill-2.5, kill+0.5].
    (pre/post chỉnh bằng --pre/--post; mặc-định bám pha kéo-cò → chạm-đầu → kill.)
  HOẶC --windows "a-b,c-d" (giây video, tay). Cửa chồng nhau → MERGE (kill sát nhau không
    decode-đúp cùng frame). Cửa start<0 → clamp 0.

DECODE (lệ dense_sweep — KHÔNG POS_MSEC seek, snap keyframe OBS ~8s = sai ngầm):
  cv2 grab TUẦN TỰ từ frame 0; chỉ retrieve+infer frame RƠI trong cửa-sổ (ngoài cửa = grab trơn,
  rẻ); qua cửa cuối → BREAK (đuôi tape không sinh gì). Deterministic → 2 lần chạy byte-giống.

OUTPUT jsonl (atomic .part→replace):
  mỗi frame trong cửa: {"t":giây,"frame_idx":n,"b":[[x1,y1,x2,y2,conf,cls],...]}  (cls 0=Body 1=Head,
  pixel gốc 1920x1080; box Body trước, Head sau — CÙNG round/thứ-tự dense_cache để khớp lưới 1fps).
  dòng cuối: {"__DONE__":true,"frames":N,"boxes":B,"src_fps":..,"windows":[[s,e],..]}.

VÍ DỤ:
  $env:PYTHONUTF8=1; & D:\\AIM\\.venv\\Scripts\\python.exe D:\\AIM\\tools\\dense_duel.py `
    --video "D:\\AIM\\vod dm\\2026-07-05 20-59-09.mp4" `
    --killtimes D:\\AIM\\outputs\\dm_run_t103\\t103\\kills.txt `
    --out D:\\AIM\\outputs\\dense_duel\\dm20260705_205909_duel.jsonl
  # cửa tay:  --windows "4.5-7.5,86-89"
  # verify parse/merge, khỏi video:  python dense_duel.py --demo

⚠ GPU: --gpu opt-in (CUDAExecutionProvider + guard VALORANT) — mirror agent_harvest.load_model.
  MODEL ĐANG TRAIN → hôm nay KHÔNG chạy --gpu; default = CPUExecutionProvider (đo-chứng CPU-EP).
"""
import argparse, json, os, sys, time

ONNX = r"D:\AIM\best.onnx"
CONF = 0.10   # = dense_sweep_cache (giữ box mờ cho mining; cùng ngưỡng → khớp lưới 1fps)
NMS = 0.45

# Reuse ONNX helpers từ yolo_dx (port đã tin — mirror dense_sweep_cache import).
sys.path.insert(0, r"D:\AIM\skills\yolo-dx\scripts")
from yolo_dx import onnx_infer, resolve_model_meta  # noqa: E402


def valorant_running():
    """Guard GPU: game đang chạy → KHÔNG đè VRAM (đổi fps in-game = đổi điều-kiện đo). Mirror transcribe.py."""
    import subprocess
    try:
        out = subprocess.run(["tasklist"], capture_output=True, text=True, timeout=15).stdout
        return "VALORANT" in out.upper()
    except Exception:
        return False  # không chắc → coi như không chạy


def make_session(onnx_path, gpu):
    import onnxruntime as ort
    providers = ["CPUExecutionProvider"]
    if gpu:
        if valorant_running():
            print("[GUARD] VALORANT đang chạy → CPU (không đè game)", file=sys.stderr)
        else:
            # mirror agent_harvest.load_model: prepend nvidia/*/bin vào PATH trước khi tạo session
            import glob as _glob
            nv = [os.path.abspath(d) for d in _glob.glob(
                os.path.join(os.path.dirname(ort.__file__), "..", "nvidia", "*", "bin"))]
            for d in nv:
                os.add_dll_directory(d)
            os.environ["PATH"] = os.pathsep.join(nv) + os.pathsep + os.environ.get("PATH", "")
            try:
                ort.preload_dlls()
            except Exception as e:
                print(f"[gpu] preload_dlls warn: {e}", file=sys.stderr)
            providers = [("CUDAExecutionProvider",
                          dict(gpu_mem_limit=1536 * 1024 * 1024,
                               arena_extend_strategy="kSameAsRequested")),
                         "CPUExecutionProvider"]
    so = ort.SessionOptions()
    cores = os.cpu_count() or 8
    so.intra_op_num_threads = max(4, cores - 4)  # chừa core cho GPU-train dataloader
    sess = ort.InferenceSession(onnx_path, sess_options=so, providers=providers)
    if gpu and "CUDAExecutionProvider" not in sess.get_providers():
        print("[gpu] WARN: CUDA EP không kích hoạt → CPU fallback", file=sys.stderr)
    return sess


def merge_windows(wins):
    """[(s,e),..] bất kỳ → list sorted MERGED, start clamp≥0. Chồng/chạm nhau (s2<=e1) → gộp."""
    ivs = sorted((max(0.0, s), e) for s, e in wins if e > max(0.0, s))
    out = []
    for s, e in ivs:
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return out


def windows_from_kills(path, pre, post):
    kills = sorted(float(x) for x in open(path).read().split())
    return merge_windows([(k - pre, k + post) for k in kills])


def parse_windows(spec):
    wins = []
    for part in spec.split(","):
        a, b = part.split("-")
        wins.append((float(a), float(b)))
    return merge_windows(wins)


def run(sess, video, windows, out_path, conf=CONF):
    import cv2
    inp_name = sess.get_inputs()[0].name
    names, imgsz, enemy = resolve_model_meta(sess, None, None, None)
    low = [n.lower() for n in names]
    head_cls = names[low.index("head")] if "head" in low else None

    cap = cv2.VideoCapture(video)
    if not cap.isOpened():
        raise SystemExit(f"không mở được video: {video}")
    src_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    last_end = windows[-1][1] if windows else 0.0
    wi = 0  # con-trỏ cửa hiện-hành (windows đã sorted+merged)

    tmp = out_path + ".part"
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    n_frames = n_box = idx = 0
    t0 = time.time()
    with open(tmp, "w", encoding="utf-8") as fo:
        while True:
            ok = cap.grab()
            if not ok:
                break
            t = idx / src_fps
            if t > last_end:
                break  # qua cửa cuối → đuôi tape vô nghĩa
            while wi < len(windows) and t > windows[wi][1]:
                wi += 1  # đã ra khỏi cửa wi
            if wi < len(windows) and windows[wi][0] <= t <= windows[wi][1]:
                ok, fr = cap.retrieve()
                if not ok:
                    break
                dets, head = onnx_infer(sess, inp_name, fr, imgsz, names, enemy,
                                        conf, NMS, extra_cls=head_cls)
                boxes = []
                for c, (x1, y1, x2, y2) in dets:
                    boxes.append([round(x1, 1), round(y1, 1), round(x2, 1), round(y2, 1),
                                  round(c, 3), 0])
                for c, (x1, y1, x2, y2) in head:
                    boxes.append([round(x1, 1), round(y1, 1), round(x2, 1), round(y2, 1),
                                  round(c, 3), 1])
                fo.write(json.dumps({"t": round(t, 3), "frame_idx": idx, "b": boxes}) + "\n")
                n_frames += 1
                n_box += len(boxes)
            idx += 1
        fo.write(json.dumps({"__DONE__": True, "frames": n_frames, "boxes": n_box,
                             "src_fps": round(src_fps, 3),
                             "windows": [[round(s, 3), round(e, 3)] for s, e in windows]}) + "\n")
    cap.release()
    os.replace(tmp, out_path)
    dt = time.time() - t0
    print(f"DONE {n_frames}fr {n_box}box qua {len(windows)} cửa ({sum(e-s for s,e in windows):.1f}s) "
          f"{dt:.0f}s {n_frames/dt if dt else 0:.0f}fr/s → {out_path}")
    return n_frames, n_box


def demo():
    """Self-check parse/merge (không cần video)."""
    assert merge_windows([(4.54, 7.54), (86.12, 89.12)]) == [[4.54, 7.54], [86.12, 89.12]]
    # kill 225.45/228.12/233.95/235.29 pre2.5/post0.5 → cửa chồng gộp 2 cụm
    w = merge_windows([(k - 2.5, k + 0.5) for k in (225.45, 228.12, 233.95, 235.29)])
    assert w == [[222.95, 228.62], [231.45, 235.79]], w
    assert merge_windows([(-3.0, 0.5)]) == [[0.0, 0.5]]           # clamp âm
    assert parse_windows("4.5-7.5,86-89") == [[4.5, 7.5], [86.0, 89.0]]
    assert windows_from_kills.__name__  # tồn tại
    print("demo OK")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--video")
    ap.add_argument("--killtimes", default=None, help="file giờ-kill (video-time, cách-trắng)")
    ap.add_argument("--windows", default=None, help='cửa tay "a-b,c-d" (giây video)')
    ap.add_argument("--pre", type=float, default=2.5, help="cửa = [kill-pre, kill+post]")
    ap.add_argument("--post", type=float, default=0.5)
    ap.add_argument("--onnx", default=ONNX)
    ap.add_argument("--conf", type=float, default=CONF, help=f"conf min (default {CONF} = dense_cache)")
    ap.add_argument("--out", default=None)
    ap.add_argument("--gpu", action="store_true", help="OPT-IN CUDAExecutionProvider (+guard VALORANT)")
    ap.add_argument("--demo", action="store_true", help="self-check parse/merge, khỏi video")
    a = ap.parse_args()

    if a.demo:
        demo(); return
    if not a.video or not a.out:
        ap.error("cần --video và --out (hoặc --demo)")
    if a.windows:
        windows = parse_windows(a.windows)
    elif a.killtimes:
        windows = windows_from_kills(a.killtimes, a.pre, a.post)
    else:
        ap.error("cần --killtimes hoặc --windows")
    if not windows:
        ap.error("không có cửa-sổ hợp-lệ")

    sess = make_session(a.onnx, a.gpu)
    print(f"onnx={os.path.basename(a.onnx)} providers={sess.get_providers()} "
          f"cửa={len(windows)} conf={a.conf}")
    run(sess, a.video, windows, a.out, a.conf)


if __name__ == "__main__":
    main()
