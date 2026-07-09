#!/usr/bin/env python3
r"""
agent_harvest.py — gặt frame + pseudo-label YOLO cho dataset_agents (additive, 2026-07-04).

Chức năng per-VOD:
  1. Xác định đoạn đáng gặt: DM -> fight_zones.json có sẵn trong outputs (tìm theo --tape token);
     ranked -> play_windows.json (spectate_gate) trong outputs/ranked; không tìm thấy -> fallback
     sample đều 1 frame / --fallback-step (mặc định 2s) toàn tape.
  2. Mỗi frame gặt (ffmpeg -ss -> PNG, CẤM cv2 POS_MSEC theo luật repo): chạy best.onnx ->
     lưu frame gốc + label YOLO-format 2 lớp (0=Body, 1=Head, normalized xywh) vào
     <out>/shards/<tag>/images|labels/. Frame TRONG fight-zone mà no_detection -> copy vào
     <out>/review_nodet/<tag>/ (ca-khó chờ nhãn vàng, KHÔNG label). Frame fallback (không zone)
     no_detection -> bỏ (đếm trong manifest).
  3. Killfeed: mốc kill (kills*.txt / kills_frame_exact.csv / *.json trong outputs, tìm theo token;
     không có -> bỏ qua + ghi chú) -> crop dải killfeed góc trên-phải -> <out>/killfeed/<tag>/kill_<t>.png.
  4. Manifest per-shard: <out>/shards/<tag>/manifest.json — đếm frame/box/nodet/killfeed + tham số.

CLASS-MAP (label ra LUÔN là 0=Body, 1=Head):
  - Model jparedesDS 2-lớp (names có 'head'/'body') -> map thẳng body->0, head->1.
  - Model keremberke 4-lớp ('dropped spike','enemy','planted spike','teammate') -> enemy->0 (Body proxy);
    KHÔNG có lớp Head thật -> KHÔNG bịa hộp Head (anti-fabrication), manifest ghi quirk.
  - Override tay: --class-map "enemy:0,head:1" (name:id, id ∈ {0,1}).

⚠ Pseudo-label = nhãn MÁY (model hiện hành tự dán) — dataset này KHÔNG phải ground-truth vàng;
  review_nodet là hàng-đợi nhãn tay. KHÔNG git add dataset (ảnh nặng — luật repo).

v2 (2026-07-04, sau vụ vòng-1 chết 5/7 shard giữa chừng — fleet 7 process onnxruntime song song
trên máy 15.7GB, process chết KHÔNG để lại stderr/event-log, 4/5 shard chết để lại ảnh-mồ-côi):
  - try/except PER-FRAME: một frame hỏng (ffmpeg/imread/onnx/alloc) chỉ mất frame đó, KHÔNG chết run;
    lỗi đếm + 20 dòng cuối vào manifest.
  - ATOMIC PAIR, label TRƯỚC ảnh: ffmpeg grab ra <stem>.tmp.png → infer → ghi label .txt TRƯỚC
    → os.replace(tmp → .png) SAU. images/ không bao giờ chứa ảnh-mồ-côi-không-label nữa.
  - processed_log.jsonl (append+flush mỗi frame) + manifest.json flush mỗi 20 frame (status=running)
    → run chết vẫn còn forensics + đếm được.
  - --resume: bỏ qua frame đã xử lý (đọc processed_log; legacy = cặp ảnh+label đủ / ảnh trong
    review_nodet); dọn xác run trước (*.tmp.png, label-không-ảnh) rồi chạy tiếp.

v2.1 (2026-07-04 đêm): --enemy-gate OPT-IN (mặc định TẮT = hành vi y cũ). Gate v1 fit trên 330 box
nhãn mắt-Phát (tools/enemy_gate.py + outputs/enemy_gate/ENEMY_GATE_V1_REPORT.md):
  - detection likely_enemy -> label như cũ; detection nghi-rác -> <shard>/gate_review.jsonl +
    crop <out>/review_gate/<tag>/ (KHÔNG vào label — chặn rác trước mắt, mắt Phát vẫn tối cao);
  - frame no-det trong zone -> RESCUE 2 kênh: (A) re-detect conf 0.10 lọc gate_box;
    (B) blob vàng-tươi-trên-thân-tối. Candidate -> <shard>/rescue_candidates.jsonl, frame vào
    review_nodet (vượt cap). Gate CHỈ xếp hàng đợi, không quyết nhãn.
  - v1.1 (07-04 đêm, triage lộ): rescue chạy CẢ frame det-toàn-nghi-rác (gated_review) —
    trước chỉ no-det nên frame có box-rác cạnh địch-thật không bao giờ được rescue (ca District
    438s); frame gated chỉ lưu ảnh vào review_nodet khi rescue có candidate.

Ví dụ:
  $env:PYTHONUTF8=1; & D:\AIM\.venv\Scripts\python.exe D:\AIM\tools\agent_harvest.py `
    --video "D:\AIM\vod dm\2026-07-03 21-01-06.mp4" --tag t100 --tape t100 `
    --out D:\AIM\dataset_agents --onnx D:\AIM\best.onnx --t-end 60
"""
import argparse, ast, csv, json, math, os, re, shutil, subprocess, sys, time
from pathlib import Path

import numpy as np


# ---------------- video / ffmpeg ----------------
def probe_video(path):
    """Metadata qua cv2 (chỉ đọc header — KHÔNG seek POS_MSEC)."""
    import cv2
    cap = cv2.VideoCapture(str(path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
    W = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    H = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    nfr = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
    cap.release()
    dur = (nfr / fps) if fps else 0.0
    return W, H, fps, dur


def ffmpeg_grab(ffmpeg, video, t, out_png):
    """Trích 1 frame tại t (giây) bằng ffmpeg input-seek (-ss trước -i = frame-accurate, nhanh)."""
    cmd = [ffmpeg, '-hide_banner', '-loglevel', 'error', '-ss', f'{t:.3f}',
           '-i', str(video), '-frames:v', '1', '-y', str(out_png)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    return r.returncode == 0 and os.path.exists(out_png) and os.path.getsize(out_png) > 0


# ---------------- ONNX inference (pattern từ yolo_dx.py — READ-ONLY reference) ----------------
def letterbox(img, size):
    import cv2
    h, w = img.shape[:2]
    s = min(size / w, size / h)
    nw, nh = round(w * s), round(h * s)
    r = cv2.resize(img, (nw, nh))
    canvas = np.full((size, size, 3), 114, np.uint8)
    px, py = (size - nw) // 2, (size - nh) // 2
    canvas[py:py + nh, px:px + nw] = r
    return canvas, s, px, py


def onnx_infer_all(sess, inp_name, img, imgsz, conf_th, nms_th):
    """Decode YOLOv8 ONNX [1,4+nc,N] -> list (cls_id, conf, (x1,y1,x2,y2)) MỌI lớp, NMS per-class."""
    import cv2
    lb, s, px, py = letterbox(img, imgsz)
    blob = lb[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255.0
    out = sess.run(None, {inp_name: blob})[0]
    out = np.squeeze(out, 0)
    if out.shape[0] < out.shape[1]:
        out = out.T                              # [N, 4+nc]
    boxes_xywh = out[:, :4]
    scores_all = out[:, 4:]
    cls_id = scores_all.argmax(1)
    cls_sc = scores_all.max(1)
    keep = cls_sc >= conf_th
    boxes_xywh, cls_id, cls_sc = boxes_xywh[keep], cls_id[keep], cls_sc[keep]
    dets = []
    for c in np.unique(cls_id):
        m = cls_id == c
        bx = boxes_xywh[m]; sc = cls_sc[m]
        x1 = bx[:, 0] - bx[:, 2] / 2; y1 = bx[:, 1] - bx[:, 3] / 2
        rects = np.stack([x1, y1, bx[:, 2], bx[:, 3]], 1).tolist()
        idx = cv2.dnn.NMSBoxes(rects, sc.tolist(), conf_th, nms_th)
        idx = np.array(idx).flatten() if len(idx) else []
        for i in idx:
            X1 = (bx[i, 0] - bx[i, 2] / 2 - px) / s; Y1 = (bx[i, 1] - bx[i, 3] / 2 - py) / s
            X2 = (bx[i, 0] + bx[i, 2] / 2 - px) / s; Y2 = (bx[i, 1] + bx[i, 3] / 2 - py) / s
            dets.append((int(c), float(sc[i]), (float(X1), float(Y1), float(X2), float(Y2))))
    return dets


def load_model(onnx_path, names_arg, gpu=False):
    import onnxruntime as ort
    if gpu:
        # --gpu OPT-IN (2026-07-05): CUDAExecutionProvider, parity-verified vs CPU (IoU>=0.9998,
        # dconf<=1e-4 tren 5 frame dm0703_eg1 — outputs/GPU_UPGRADE_2026-07-05.md). EXAM/doi-chung
        # = CPU-EP VINH VIEN (khong truyen --gpu khi cham thi). Can onnxruntime-gpu (CUDA-12 build,
        # vd 1.26.0) + nvidia-* cu12 wheels; cuDNN load engine sub-DLL qua PATH -> phai prepend
        # nvidia/*/bin vao PATH TRUOC khi tao session (add_dll_directory khong du).
        import glob as _glob
        nv_dirs = [os.path.abspath(d) for d in _glob.glob(
            os.path.join(os.path.dirname(ort.__file__), '..', 'nvidia', '*', 'bin'))]
        for _d in nv_dirs:
            os.add_dll_directory(_d)
        os.environ['PATH'] = os.pathsep.join(nv_dirs) + os.pathsep + os.environ.get('PATH', '')
        try:
            ort.preload_dlls()
        except Exception as e:
            print(f'[gpu] preload_dlls warn: {e}', file=sys.stderr)
        providers = [('CUDAExecutionProvider',
                      dict(gpu_mem_limit=1536 * 1024 * 1024,   # tran 1.5GB — khong nuot VRAM cua train
                           arena_extend_strategy='kSameAsRequested')),
                     'CPUExecutionProvider']
    else:
        providers = ['CPUExecutionProvider']   # DEFAULT: hanh vi cu y nguyen byte-mot
    sess = ort.InferenceSession(str(onnx_path), providers=providers)
    if gpu and 'CUDAExecutionProvider' not in sess.get_providers():
        print('[gpu] WARN: CUDA EP khong kich hoat -> chay CPU fallback '
              '(kiem tra onnxruntime-gpu + nvidia-*-cu12 wheels)', file=sys.stderr)
    inp = sess.get_inputs()[0]
    inp_name = inp.name
    imgsz = int(inp.shape[-1]) if isinstance(inp.shape[-1], int) else 640
    names = None
    meta = sess.get_modelmeta().custom_metadata_map or {}
    if 'names' in meta:                       # ultralytics export nhúng dict-repr
        try:
            d = ast.literal_eval(meta['names'])
            names = [d[k] for k in sorted(d)]
        except Exception:
            names = None
    if names is None:
        names = [n.strip() for n in names_arg.split(',')]
    return sess, inp_name, imgsz, names, meta


def build_class_map(names, override):
    """name(lower) -> output id (0=Body, 1=Head). Chỉ map lớp NGƯỜI; không bịa Head."""
    if override:
        cm = {}
        for pair in override.split(','):
            k, v = pair.split(':')
            cm[k.strip().lower()] = int(v)
        return cm, 'override'
    low = [n.lower() for n in names]
    if 'head' in low or 'body' in low:        # jparedesDS-style
        cm = {}
        if 'body' in low: cm['body'] = 0
        if 'head' in low: cm['head'] = 1
        return cm, 'jparedesDS(head/body)'
    if 'enemy' in low:                        # keremberke-style: enemy -> Body proxy, KHÔNG có Head
        return {'enemy': 0}, 'keremberke(enemy->Body proxy, NO head class)'
    return {}, 'unknown_names'


# ---------------- segment sources ----------------
def load_fight_zones(p):
    j = json.load(open(p, encoding='utf-8'))
    return [(float(z['v_start']), float(z['v_end'])) for z in j.get('zones', [])]


def load_play_windows(p):
    j = json.load(open(p, encoding='utf-8'))
    return [(float(a), float(b)) for a, b in j]


def merge_segments(segs):
    segs = sorted((a, b) for a, b in segs if b > a)
    out = []
    for a, b in segs:
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def find_newest(root, name_pattern, token):
    """rglob name_pattern dưới root, giữ path chứa token (case-insens), trả file mới nhất."""
    tok = token.lower()
    hits = [p for p in Path(root).rglob(name_pattern) if p.is_file() and tok in str(p).lower()]
    if not hits:
        return None
    return max(hits, key=lambda p: p.stat().st_mtime)


# ---------------- kills ----------------
def parse_kill_times(p):
    p = Path(p)
    txt = p.read_text(encoding='utf-8', errors='replace')
    if p.suffix.lower() == '.csv':
        rows = list(csv.DictReader(txt.splitlines()))
        for col in ('kill_video_t', 'kill_t', 't_video', 't'):
            if rows and col in rows[0]:
                out = []
                for r in rows:
                    try: out.append(float(r[col]))
                    except (ValueError, TypeError): pass
                return sorted(out)
        return []
    if p.suffix.lower() == '.json':
        j = json.loads(txt)
        if isinstance(j, list):
            out = []
            for it in j:
                if isinstance(it, (int, float)):
                    out.append(float(it))
                elif isinstance(it, dict):
                    for k in ('kill_video_t', 't_video', 't', 'time'):
                        if k in it:
                            try: out.append(float(it[k])); break
                            except (ValueError, TypeError): pass
            return sorted(out)
        return []
    # .txt: float phân-cách whitespace/phẩy (format kills.txt của windowed_killmark)
    return sorted(float(x) for x in re.split(r'[\s,]+', txt.strip()) if x
                  and re.match(r'^-?\d+(\.\d+)?$', x))


# ---------------- main ----------------
def main():
    ap = argparse.ArgumentParser(description='Gặt frame + pseudo-label YOLO (0=Body,1=Head) cho dataset_agents')
    ap.add_argument('--video', required=True)
    ap.add_argument('--csv', default=None, help='mouse csv (ghi vào manifest cho provenance; không bắt buộc)')
    ap.add_argument('--tag', required=True, help='tên shard (dataset_agents/shards/<tag>)')
    ap.add_argument('--tape', default=None, help='token tìm outputs (fight_zones/kills) — mặc định = --tag')
    ap.add_argument('--out', default=r'D:\AIM\dataset_agents')
    ap.add_argument('--outputs-root', default=r'D:\AIM\outputs', help='gốc tìm fight_zones/play_windows/kills')
    ap.add_argument('--onnx', default=r'D:\AIM\best.onnx')
    ap.add_argument('--names', default='dropped spike,enemy,planted spike,teammate',
                    help='fallback khi ONNX không nhúng names')
    ap.add_argument('--class-map', default=None, help='override name:id, vd "enemy:0" hay "body:0,head:1"')
    ap.add_argument('--conf', type=float, default=0.35, help='ngưỡng conf pseudo-label (cao hơn yolo_dx 0.15 — ưu tiên precision)')
    ap.add_argument('--nms', type=float, default=0.5)
    ap.add_argument('--zones', default=None, help='đường dẫn fight_zones.json (bỏ auto-search)')
    ap.add_argument('--play-windows', default=None, help='đường dẫn play_windows.json (ranked)')
    ap.add_argument('--kills', default=None, help='kills.txt/csv/json (bỏ auto-search)')
    ap.add_argument('--zone-step', type=float, default=0.5, help='giây/frame TRONG zone')
    ap.add_argument('--fallback-step', type=float, default=2.0, help='giây/frame khi KHÔNG có zone (spec: 1 frame/2s)')
    ap.add_argument('--max-frames', type=int, default=None)
    ap.add_argument('--t-start', type=float, default=0.0)
    ap.add_argument('--t-end', type=float, default=None, help='giới hạn đoạn xử lý (dry-test)')
    ap.add_argument('--kf-box', default='0.60,0.03,0.998,0.30', help='killfeed crop x1,y1,x2,y2 (fraction màn)')
    ap.add_argument('--review-cap', type=int, default=300, help='trần số frame nodet đưa vào review_nodet')
    ap.add_argument('--vm-h', type=float, default=0.55, help='viewmodel-gate: h_n >= mức này VÀ chạm đáy -> FP súng-mình, bỏ (0 = tắt)')
    ap.add_argument('--vm-y2', type=float, default=0.92, help='viewmodel-gate: y2_n >= mức này = chạm đáy màn')
    ap.add_argument('--dark-thresh', type=float, default=18.0, help='frame tối hơn = loading/dead -> bỏ (cùng yolo_dx)')
    ap.add_argument('--enemy-gate', action='store_true',
                    help='OPT-IN enemy-gate v1 (tools/enemy_gate.py, fit nhãn mắt-Phát 07-04): '
                         'box likely_enemy -> label như cũ; box review -> gate_review.jsonl + crop '
                         '(KHÔNG vào label); frame no-det trong zone -> rescue 2 kênh (low-conf '
                         '0.10 + blob vàng) ghi rescue_candidates.jsonl. Gate CHỈ xếp hàng đợi — '
                         'mắt Phát tối cao. Mặc định TẮT = hành vi y cũ.')
    ap.add_argument('--enemy-gate-v2', action='store_true',
                    help='Dùng gate v2 (sat_p90 có-điều-kiện + h_n nới, re-fit 07-06 — '
                         'GATE_V2_FIT_2026-07-06.md) thay v1. Chỉ có tác dụng khi --enemy-gate. '
                         'v1 vẫn là mặc định; đổi default = quyết định Phát.')
    ap.add_argument('--rescue-conf', type=float, default=0.10,
                    help='conf sàn kênh-A rescue (chỉ dùng khi --enemy-gate)')
    ap.add_argument('--gpu', action='store_true',
                    help='OPT-IN: infer bang CUDAExecutionProvider (RTX 3050, parity-verified '
                         '07-05, ~7x nhanh hon CPU per-frame). Mac dinh TAT = CPU y cu. '
                         '⚠ EXAM/doi-chung vinh vien CPU — KHONG bat co nay khi cham thi.')
    ap.add_argument('--ffmpeg', default='ffmpeg')
    ap.add_argument('--resume', action='store_true',
                    help='bỏ qua frame đã xử lý (processed_log.jsonl / cặp ảnh+label đủ / review_nodet) + dọn xác run chết')
    args = ap.parse_args()

    import cv2
    t0 = time.time()
    video = Path(args.video)
    if not video.exists():
        sys.exit(f'FATAL: video không tồn tại: {video}')
    token = args.tape or args.tag
    W, H, fps, vdur = probe_video(video)
    t_end = min(args.t_end, vdur) if args.t_end else vdur
    t_start = max(0.0, args.t_start)

    # --- dirs ---
    out_root = Path(args.out)
    shard = out_root / 'shards' / args.tag
    img_dir = shard / 'images'; lbl_dir = shard / 'labels'
    review_dir = out_root / 'review_nodet' / args.tag
    kf_dir = out_root / 'killfeed' / args.tag
    for d in (img_dir, lbl_dir):
        d.mkdir(parents=True, exist_ok=True)

    # --- model ---
    sess, inp_name, imgsz, names, meta = load_model(args.onnx, args.names, gpu=args.gpu)
    class_map, map_kind = build_class_map(names, args.class_map)
    if not class_map:
        sys.exit(f'FATAL: không map được lớp nào từ names={names} — truyền --class-map tay.')
    quirk_no_head = 1 not in class_map.values()

    # --- enemy-gate (opt-in) ---
    eg = None
    gate_dir = out_root / 'review_gate' / args.tag
    if args.enemy_gate:
        sys.path.insert(0, str(Path(__file__).parent))
        import enemy_gate as eg  # noqa: F811
        gate_ver = 'v2' if args.enemy_gate_v2 else 'v1'
        if not args.resume:      # log gate cũ = của run khác, không trộn (cùng lệ processed_log)
            (shard / 'gate_review.jsonl').unlink(missing_ok=True)
            (shard / 'rescue_candidates.jsonl').unlink(missing_ok=True)
        gate_log = open(shard / 'gate_review.jsonl', 'a', encoding='utf-8')
        rescue_log = open(shard / 'rescue_candidates.jsonl', 'a', encoding='utf-8')

    # --- segments ---
    seg_source = None; segs = []
    if args.zones:
        segs = load_fight_zones(args.zones); seg_source = f'fight_zones (explicit): {args.zones}'
    elif args.play_windows:
        segs = load_play_windows(args.play_windows); seg_source = f'play_windows (explicit): {args.play_windows}'
    else:
        fz = find_newest(args.outputs_root, 'fight_zones.json', token)
        if fz:
            segs = load_fight_zones(fz); seg_source = f'fight_zones (auto): {fz}'
        else:
            pw = find_newest(Path(args.outputs_root) / 'ranked', 'play_windows.json', token)
            if pw:
                segs = load_play_windows(pw); seg_source = f'play_windows (auto): {pw}'
    in_zone_mode = bool(segs)
    if not in_zone_mode:
        segs = [(t_start, t_end)]
        seg_source = f'FALLBACK sample đều 1 frame/{args.fallback_step}s (không tìm thấy fight_zones/play_windows cho token "{token}")'
    # clip vào [t_start, t_end] + merge
    segs = merge_segments([(max(a, t_start), min(b, t_end)) for a, b in segs])

    step = args.zone_step if in_zone_mode else args.fallback_step
    times = []
    for a, b in segs:
        t = a
        while t <= b + 1e-9:
            times.append(round(t, 3))
            t += step
    times = sorted(set(times))
    if args.max_frames and len(times) > args.max_frames:
        idx = np.linspace(0, len(times) - 1, args.max_frames).round().astype(int)
        times = [times[i] for i in sorted(set(idx.tolist()))]

    # --- resume state (v2) ---
    log_path = shard / 'processed_log.jsonl'
    done = {}                                  # stem -> record đã xử lý (bỏ qua khi resume)
    if args.resume:
        # dọn xác run chết: tmp mồ-côi + label-không-ảnh (crash giữa label-write và rename)
        for junk in img_dir.glob('*.tmp.png'):
            junk.unlink(missing_ok=True)
        for lb in lbl_dir.glob('*.txt'):
            if not (img_dir / (lb.stem + '.png')).exists():
                lb.unlink(missing_ok=True)
        if log_path.exists():
            for ln in log_path.read_text(encoding='utf-8').splitlines():
                try:
                    rec = json.loads(ln)
                    done[rec['stem']] = rec
                except (json.JSONDecodeError, KeyError, TypeError):
                    continue                   # dòng cụt do crash giữa lúc ghi log — bỏ
        # legacy (shard vòng-1 không có log): cặp ảnh+label đủ / ảnh nằm review = coi như xong
        for im in img_dir.glob('*.png'):
            if im.stem not in done and (lbl_dir / (im.stem + '.txt')).exists():
                done[im.stem] = dict(stem=im.stem, outcome='labeled', n_box=None, conf_sum=None, n_vm=0)
        if review_dir.exists():
            for im in review_dir.glob('*.png'):
                done.setdefault(im.stem, dict(stem=im.stem, outcome='nodet_review',
                                              n_box=None, conf_sum=None, n_vm=0))
    else:
        log_path.unlink(missing_ok=True)       # log cũ = của run khác, không trộn

    # --- counters (replay từ done khi resume; box đếm lại từ label file = nguồn sự thật) ---
    def _n(outcome):
        return sum(1 for r in done.values() if r.get('outcome') == outcome)
    n_saved = _n('labeled')
    n_nodet_review = _n('nodet_review'); n_nodet_drop = _n('nodet_dropped')
    n_dark = _n('dark'); n_grab_fail = _n('grab_fail'); n_frame_err = _n('error')
    n_vm_drop = sum(r.get('n_vm') or 0 for r in done.values())
    n_resumed = len(done)
    n_gate_rev = sum(r.get('n_gate_rev') or 0 for r in done.values())
    n_gated_frames = _n('gated_review')
    n_rescue_a = sum(r.get('n_rescue_a') or 0 for r in done.values())
    n_rescue_b = sum(r.get('n_rescue_b') or 0 for r in done.values())
    n_rescue_skip = sum(1 for r in done.values() if r.get('rescue_note'))
    boxes_per_class = {0: 0, 1: 0}
    if args.resume:
        for lb in lbl_dir.glob('*.txt'):
            for ln in lb.read_text(encoding='utf-8').splitlines():
                ln = ln.strip()
                if ln:
                    try: c = int(ln.split()[0])
                    except ValueError: continue
                    boxes_per_class[c] = boxes_per_class.get(c, 0) + 1
    conf_sum = sum(r['conf_sum'] for r in done.values()
                   if r.get('conf_sum') is not None)
    conf_n = sum(r['n_box'] for r in done.values()
                 if r.get('conf_sum') is not None and r.get('n_box'))
    err_last = []                              # 20 lỗi cuối cho manifest
    n_processed = 0
    name_by_id = {i: n for i, n in enumerate(names)}

    # --- manifest flush (mỗi 20 frame + cuối run) — run chết vẫn còn forensics ---
    kf_state = dict(n_kf=0, kf_note=None, kills_src=None)

    def flush_manifest(status):
        n_boxes_now = sum(boxes_per_class.values())
        manifest = dict(
            tool='agent_harvest.py v2 (2026-07-04, per-frame try/except + atomic pair + resume + manifest flush)',
            status=status,
            video=str(video), mouse_csv=args.csv, tag=args.tag, tape_token=token,
            video_meta=dict(W=W, H=H, fps=round(fps, 3), dur_s=round(vdur, 2)),
            window=[t_start, round(t_end, 2)],
            segments_source=seg_source, n_segments=len(segs),
            segment_span_s=round(sum(b - a for a, b in segs), 1),
            sampling=dict(zone_step=args.zone_step, fallback_step=args.fallback_step,
                          in_zone_mode=in_zone_mode, max_frames=args.max_frames,
                          n_frame_times=len(times)),
            model=dict(onnx=str(args.onnx), imgsz=imgsz, conf=args.conf, nms=args.nms,
                       providers=sess.get_providers(),   # provenance: CPU hay CUDA (--gpu)

                       names=names, class_map=class_map, class_map_kind=map_kind,
                       label_classes={0: 'Body', 1: 'Head'}),
            counts=dict(frames_labeled=n_saved, boxes_total=n_boxes_now,
                        boxes_body=boxes_per_class.get(0, 0), boxes_head=boxes_per_class.get(1, 0),
                        mean_conf=round(conf_sum / conf_n, 3) if conf_n else None,
                        nodet_review=n_nodet_review, nodet_dropped=n_nodet_drop,
                        viewmodel_fp_dropped=n_vm_drop,
                        dark_skipped=n_dark, grab_failed=n_grab_fail,
                        frame_errors=n_frame_err, resumed_skipped=n_resumed if args.resume else 0,
                        killfeed_crops=kf_state['n_kf']),
            enemy_gate=(dict(version=(eg.GATE_VERSION_V2 if args.enemy_gate_v2 else eg.GATE_VERSION),
                             boxes_to_review=n_gate_rev, frames_all_gated=n_gated_frames,
                             rescue_lowconf_cands=n_rescue_a, rescue_blob_cands=n_rescue_b,
                             rescue_budget_skipped=n_rescue_skip,
                             note='gate CHỈ xếp hàng đợi (likely->label, review->gate_review.jsonl'
                                  '+crop, rescue->rescue_candidates.jsonl) — mắt Phát tối cao')
                        if eg else None),
            errors_last=err_last[-20:],
            kills_source=kf_state['kills_src'], killfeed_note=kf_state['kf_note'],
            kf_box_frac=args.kf_box,
            quirks=([
                'model hiện hành KHÔNG có lớp Head (names keremberke 4-lớp) -> label chỉ có 0=Body '
                '(enemy proxy); KHÔNG bịa hộp Head. Muốn Head thật cần model jparedesDS 2-lớp.'
            ] if quirk_no_head else []),
            note='Pseudo-label MÁY (model tự dán) — không phải ground-truth; review_nodet = hàng-đợi nhãn tay. KHÔNG git add.',
            resume=bool(args.resume),
            runtime_s=round(time.time() - t0, 1),
        )
        (shard / 'manifest.json').write_text(json.dumps(manifest, indent=2, ensure_ascii=False),
                                             encoding='utf-8')
        return manifest

    # --- harvest loop (v2: label TRƯỚC ảnh, per-frame try/except, log append+flush) ---
    logf = open(log_path, 'a', encoding='utf-8')
    for t in times:
        stem = f'{args.tag}_{int(round(t * 100)):08d}'
        if stem in done:
            continue                           # --resume: đã xử lý ở run trước
        tmp = img_dir / f'{stem}.tmp.png'
        png = img_dir / f'{stem}.png'
        outcome, nb, cfs, nvm = 'error', 0, 0.0, 0
        ngr = nra = nrb = 0; rescue_note = None
        try:
            if not ffmpeg_grab(args.ffmpeg, video, t, tmp):
                outcome = 'grab_fail'
            else:
                fr = cv2.imread(str(tmp))
                if fr is None:
                    outcome = 'grab_fail'
                elif fr.mean() < args.dark_thresh:   # loading/death-cam tối — không phải frame chơi
                    outcome = 'dark'
                else:
                    dets = onnx_infer_all(sess, inp_name, fr, imgsz, args.conf, args.nms)
                    lines = []
                    for cid, cf, (x1, y1, x2, y2) in dets:
                        nm = name_by_id.get(cid, str(cid)).lower()
                        if nm not in class_map:
                            continue
                        x1 = max(0.0, min(x1, W)); x2 = max(0.0, min(x2, W))
                        y1 = max(0.0, min(y1, H)); y2 = max(0.0, min(y2, H))
                        if x2 - x1 < 2 or y2 - y1 < 2:
                            continue
                        # viewmodel-gate (eye-verified t100 39.21s): súng/tay MÌNH bị model dán 'enemy' —
                        # hộp khổng-lồ (h_n≥vm-h) CHẠM ĐÁY màn (y2_n≥vm-y2). Địch thật hiếm khi vừa cao 55%+
                        # vừa dính đáy trong frame gặt. Họ hàng gate SAHI yolo_dx (cy_n/h_n) nhưng nới close-range.
                        if args.vm_h > 0 and (y2 - y1) / H >= args.vm_h and y2 / H >= args.vm_y2:
                            nvm += 1
                            continue
                        if eg:
                            tier, gf = eg.gate_box(fr, (x1, y1, x2, y2), version=gate_ver)
                            if tier != 'likely_enemy':
                                # hàng đợi mắt: crop + jsonl, KHÔNG vào label (chặn rác trước mắt)
                                ngr += 1
                                gate_dir.mkdir(parents=True, exist_ok=True)
                                mx = max(20, int(0.3 * (x2 - x1))); my = max(20, int(0.3 * (y2 - y1)))
                                cr = fr[max(0, int(y1) - my):min(H, int(y2) + my),
                                        max(0, int(x1) - mx):min(W, int(x2) + mx)]
                                cv2.imwrite(str(gate_dir / f'{stem}_r{ngr}.png'), cr)
                                gate_log.write(json.dumps(dict(
                                    stem=stem, t=t, conf=round(cf, 3),
                                    xyxy=[round(v, 1) for v in (x1, y1, x2, y2)],
                                    reasons=gf['reasons'], feat=gf)) + '\n')
                                gate_log.flush()
                                continue
                        oc = class_map[nm]
                        cxn = (x1 + x2) / 2 / W; cyn = (y1 + y2) / 2 / H
                        wn = (x2 - x1) / W; hn = (y2 - y1) / H
                        lines.append(f'{oc} {cxn:.6f} {cyn:.6f} {wn:.6f} {hn:.6f}')
                        cfs += cf
                    if lines:
                        # ATOMIC PAIR: label ghi TRƯỚC, ảnh rename SAU -> không bao giờ ảnh-mồ-côi
                        (lbl_dir / f'{stem}.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8')
                        os.replace(tmp, png)
                        outcome, nb = 'labeled', len(lines)
                        for ln in lines:
                            c = int(ln.split()[0])
                            boxes_per_class[c] = boxes_per_class.get(c, 0) + 1
                    elif eg and in_zone_mode:
                        # v1.1: RESCUE chạy cho CẢ frame no-det LẪN frame det-toàn-nghi-rác
                        # (trước chỉ no-det → sót ca District 438s: frame có box rác nên không
                        # bao giờ tới rescue dù địch-thật 11×30px đứng cạnh — triage 07-04 lộ).
                        cands = []
                        for cid2, cf2, (a1, b1, a2, b2) in onnx_infer_all(
                                sess, inp_name, fr, imgsz, args.rescue_conf, args.nms):
                            nm2 = name_by_id.get(cid2, str(cid2)).lower()
                            if nm2 not in class_map or cf2 >= args.conf:
                                continue
                            a1 = max(0.0, min(a1, W)); a2 = max(0.0, min(a2, W))
                            b1 = max(0.0, min(b1, H)); b2 = max(0.0, min(b2, H))
                            if a2 - a1 < 2 or b2 - b1 < 2:
                                continue
                            if args.vm_h > 0 and (b2 - b1) / H >= args.vm_h and b2 / H >= args.vm_y2:
                                continue
                            tier2, gf2 = eg.gate_box(fr, (a1, b1, a2, b2), version=gate_ver)
                            if tier2 == 'likely_enemy':
                                nra += 1
                                cands.append(dict(channel='lowconf', conf=round(cf2, 3),
                                                  xyxy=[round(v, 1) for v in (a1, b1, a2, b2)],
                                                  feat=gf2))
                        blobs, rescue_note = eg.blob_rescue(fr)
                        for bb3, ft3 in blobs:
                            nrb += 1
                            cands.append(dict(channel='blob',
                                              xyxy=[round(v, 1) for v in bb3], feat=ft3))
                        if cands:
                            rescue_log.write(json.dumps(dict(stem=stem, t=t, note=rescue_note,
                                                             cands=cands)) + '\n')
                            rescue_log.flush()
                        # frame có rescue-candidate được VƯỢT review_cap (ca hiếm, đáng mắt);
                        # frame gated (det-toàn-rác) chỉ lưu ảnh khi rescue có candidate
                        if (nra + nrb) > 0 or (ngr == 0 and n_nodet_review < args.review_cap):
                            review_dir.mkdir(parents=True, exist_ok=True)
                            shutil.move(str(tmp), str(review_dir / f'{stem}.png'))
                            outcome = 'gated_review' if ngr > 0 else 'nodet_review'
                        else:
                            outcome = 'gated_review' if ngr > 0 else 'nodet_dropped'
                    elif eg and ngr > 0:
                        outcome = 'gated_review'   # det-toàn-rác NGOÀI zone (fallback mode) — crop đã lưu
                    elif in_zone_mode and n_nodet_review < args.review_cap:
                        review_dir.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(tmp), str(review_dir / f'{stem}.png'))
                        outcome = 'nodet_review'
                    else:
                        outcome = 'nodet_dropped'
        except Exception as e:                 # v2: một frame hỏng KHÔNG giết run
            outcome = 'error'
            err_last.append(f'{stem} t={t}: {type(e).__name__}: {e}')
            del err_last[:-20]
            (lbl_dir / f'{stem}.txt').unlink(missing_ok=True)  # chống label-mồ-côi (crash giữa label và rename)
        finally:
            tmp.unlink(missing_ok=True)        # xác tạm (mọi nhánh trừ labeled đã rename)
        if outcome == 'labeled':
            n_saved += 1; conf_sum += cfs; conf_n += nb
        elif outcome == 'nodet_review': n_nodet_review += 1
        elif outcome == 'nodet_dropped': n_nodet_drop += 1
        elif outcome == 'gated_review': n_gated_frames += 1
        elif outcome == 'dark': n_dark += 1
        elif outcome == 'grab_fail': n_grab_fail += 1
        elif outcome == 'error': n_frame_err += 1
        n_vm_drop += nvm
        n_gate_rev += ngr; n_rescue_a += nra; n_rescue_b += nrb
        if rescue_note: n_rescue_skip += 1
        rec = dict(stem=stem, t=t, outcome=outcome, n_box=nb,
                   conf_sum=round(cfs, 4), n_vm=nvm)
        if args.enemy_gate:
            rec.update(n_gate_rev=ngr, n_rescue_a=nra, n_rescue_b=nrb, rescue_note=rescue_note)
        logf.write(json.dumps(rec) + '\n')
        logf.flush()
        n_processed += 1
        if n_processed % 20 == 0:
            flush_manifest('running')
    logf.close()
    if eg:
        gate_log.close(); rescue_log.close()

    # --- killfeed (per-kill try/except — một crop hỏng không giết run) ---
    ksrc = args.kills
    if not ksrc:
        for pat in ('kills_filtered.txt', 'kills.txt', 'kills_frame_exact.csv'):
            hit = find_newest(args.outputs_root, pat, token)
            if hit:
                ksrc = str(hit); break
    if ksrc and Path(ksrc).exists():
        kf_state['kills_src'] = ksrc
        ktimes = [k for k in parse_kill_times(ksrc) if t_start <= k <= t_end]
        fx1, fy1, fx2, fy2 = [float(v) for v in args.kf_box.split(',')]
        X1, Y1, X2, Y2 = int(fx1 * W), int(fy1 * H), int(fx2 * W), int(fy2 * H)
        tmp = shard / '_kf_tmp.png'
        for k in ktimes:
            try:
                if not ffmpeg_grab(args.ffmpeg, video, k, tmp):
                    continue
                fr = cv2.imread(str(tmp))
                if fr is None:
                    continue
                crop = fr[Y1:Y2, X1:X2]
                kf_dir.mkdir(parents=True, exist_ok=True)
                cv2.imwrite(str(kf_dir / f'kill_{k:08.2f}.png'), crop)
                kf_state['n_kf'] += 1
            except Exception as e:
                err_last.append(f'killfeed k={k}: {type(e).__name__}: {e}')
                del err_last[:-20]
        tmp.unlink(missing_ok=True)
        if not ktimes:
            kf_state['kf_note'] = f'kills source có nhưng 0 mốc trong [{t_start},{t_end:.1f}]s'
    else:
        kf_state['kf_note'] = f'KHÔNG tìm thấy kills/killmark cho token "{token}" -> BỎ QUA bước killfeed (theo spec)'

    # --- manifest cuối ---
    manifest = flush_manifest('complete')
    print(json.dumps(manifest, indent=2, ensure_ascii=False))
    print(f'-> shard: {shard}')


if __name__ == '__main__':
    main()
