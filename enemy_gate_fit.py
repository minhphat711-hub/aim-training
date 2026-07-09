#!/usr/bin/env python3
r"""
enemy_gate_fit.py — dựng bảng calibration per-box cho enemy-gate v1 (2026-07-04).

Nguồn nhãn (TẤT CẢ mắt-Phát 07-04):
  1. shards/dm0703_v2 + t102_v2: label hiện tại = box ĐỊCH đã prune (chân lý, KHÔNG đụng);
     box RÁC gốc đã bị prune khỏi label -> TÁI LẬP bằng re-inference best.onnx trên chính ảnh
     shard (pseudo-label deterministic: cùng conf 0.35 + vm-gate như agent_harvest v2).
     Chỉ lấy rác từ tile verdict=KHONG_phai_dich (mọi box gốc trên tile đó = rác theo mắt Phát).
     Map idx->label_file: dm0703_v2 = IDX_LABEL_MAP_reconstructed.json (verify sample seed-42
     khớp 24/24 + 4 file xóa rơi đúng 4 ô DROP_IMAGE); t102_v2 = idx-200 -> sorted(labels)
     (verify 7/7 tile có-box = đúng tile dich/MIXED).
  2. GOLD_pilot88_phat.json: 101 box body_xyxy + is_enemy trên frame train_pool (dm0703 v1/
     ranked3/ranked4/t100).

Xuất: outputs/enemy_gate/calib_boxes.csv (1 dòng/box: nguồn, nhãn, geometry, position,
      yellow-features nhiều biến-thể HSV×vùng) — bước fit ngưỡng đọc file này.

⚠ KHÔNG ghi/đổi bất kỳ label nào trong shard (label = chân lý mắt Phát).
Chạy: $env:PYTHONUTF8=1; & D:\AIM\.venv\Scripts\python.exe D:\AIM\tools\enemy_gate_fit.py --build
"""
import argparse, json, sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from agent_harvest import load_model, onnx_infer_all  # noqa: E402

AIM = Path(r'D:\AIM')
OUT = AIM / 'outputs' / 'enemy_gate'

# các biến-thể ngưỡng yellow để khảo sát (H OpenCV 0-179)
HSV_VARIANTS = {
    'strict_v0': ((22, 38), 110, 140),   # đúng v0 đã RỚT — giữ làm đối chứng
    'medium':    ((20, 40), 80, 110),
    'loose':     ((15, 45), 50, 90),
    'vloose':    ((12, 48), 35, 70),
}


def yellow_mask(hsv, variant):
    (h0, h1), smin, vmin = HSV_VARIANTS[variant]
    H, S, V = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    return (H >= h0) & (H <= h1) & (S >= smin) & (V >= vmin)


def box_features(frame_bgr, x1, y1, x2, y2):
    """Geometry + position + yellow-features cho 1 box (pixel xyxy, frame BGR)."""
    import cv2
    Hf, Wf = frame_bgr.shape[:2]
    x1 = max(0, min(int(round(x1)), Wf - 1)); x2 = max(x1 + 1, min(int(round(x2)), Wf))
    y1 = max(0, min(int(round(y1)), Hf - 1)); y2 = max(y1 + 1, min(int(round(y2)), Hf))
    w, h = x2 - x1, y2 - y1
    feat = dict(
        w_px=w, h_px=h, aspect=round(h / w, 3), h_n=round(h / Hf, 5),
        area_frac=round(w * h / (Wf * Hf), 6),
        cx_n=round((x1 + x2) / 2 / Wf, 4), cy_n=round((y1 + y2) / 2 / Hf, 4),
        y1_n=round(y1 / Hf, 4), y2_n=round(y2 / Hf, 4),
    )
    # vùng mở rộng (viền địch ôm silhouette, có thể lòi ra mép box pseudo-label)
    mx, my = max(3, int(0.15 * w)), max(3, int(0.15 * h))
    ex1, ey1 = max(0, x1 - mx), max(0, y1 - my)
    ex2, ey2 = min(Wf, x2 + mx), min(Hf, y2 + my)
    crop = frame_bgr[ey1:ey2, ex1:ex2]
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    # tọa độ box gốc trong crop
    bx1, by1, bx2, by2 = x1 - ex1, y1 - ey1, x2 - ex1, y2 - ey1
    for name in HSV_VARIANTS:
        m = yellow_mask(hsv, name)
        inner = m[by1:by2, bx1:bx2]
        n_in = int(inner.sum()); n_exp = int(m.sum())
        feat[f'y_{name}_n_in'] = n_in
        feat[f'y_{name}_frac_in'] = round(n_in / max(1, w * h), 5)
        feat[f'y_{name}_n_exp'] = n_exp
        feat[f'y_{name}_frac_exp'] = round(n_exp / max(1, m.size), 5)
    # thống kê hue của pixel "sáng + có màu" trong box (chẩn đoán ngoài 4 variant)
    Hh = hsv[by1:by2, bx1:bx2, 0]; Ss = hsv[by1:by2, bx1:bx2, 1]; Vv = hsv[by1:by2, bx1:bx2, 2]
    sel = (Ss >= 40) & (Vv >= 80)
    if sel.sum() >= 5:
        hues = Hh[sel].astype(int)
        yel = (hues >= 12) & (hues <= 48)
        feat['hue_yellow_share'] = round(float(yel.mean()), 4)
        feat['n_colored'] = int(sel.sum())
    else:
        feat['hue_yellow_share'] = 0.0
        feat['n_colored'] = int(sel.sum())
    # ---- cấu-trúc vàng (viền địch = contour MỎNG bám silhouette; texture map = mảng ĐẶC) ----
    m_loose = yellow_mask(hsv, 'loose').astype(np.uint8)
    n_loose = int(m_loose.sum())
    if n_loose >= 8:
        er = cv2.erode(m_loose, np.ones((3, 3), np.uint8))
        feat['y_thin_ratio'] = round(1.0 - float(er.sum()) / n_loose, 4)   # cao = mỏng (viền)
        # lõi box (giữa 50%×50%): viền địch né lõi, texture phủ lõi
        cy1 = by1 + int(0.25 * h); cy2 = by2 - int(0.25 * h)
        cxa = bx1 + int(0.25 * w); cxb = bx2 - int(0.25 * w)
        core = m_loose[max(0, cy1):max(0, cy2), max(0, cxa):max(0, cxb)]
        core_area = max(1, core.size)
        feat['y_core_frac'] = round(float(core.sum()) / core_area, 5)
        inner_frac = feat['y_loose_frac_in']
        feat['y_core_vs_in'] = round(feat['y_core_frac'] / max(1e-4, inner_frac), 3)
        ys = hsv[:, :, 1][m_loose.astype(bool)]
        feat['y_sat_mean'] = round(float(ys.mean()), 1)
        feat['y_sat_p90'] = round(float(np.percentile(ys, 90)), 1)
    else:
        feat['y_thin_ratio'] = -1.0
        feat['y_core_frac'] = 0.0
        feat['y_core_vs_in'] = -1.0
        feat['y_sat_mean'] = 0.0
        feat['y_sat_p90'] = 0.0
    return feat


def yolo_to_xyxy(line, Wf, Hf):
    p = line.split()
    cx, cy, w, h = float(p[1]) * Wf, float(p[2]) * Hf, float(p[3]) * Wf, float(p[4]) * Hf
    return cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2


def iou(a, b):
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    iw, ih = max(0, ix2 - ix1), max(0, iy2 - iy1)
    inter = iw * ih
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


def build(args):
    import cv2
    OUT.mkdir(parents=True, exist_ok=True)
    sess, inp_name, imgsz, names, _ = load_model(args.onnx, 'dropped spike,enemy,planted spike,teammate')
    name_by_id = {i: n.lower() for i, n in enumerate(names)}
    # metadata-agnostic person-class: keremberke='enemy', v3b/jparedesDS='body'. (swap 07-06)
    person_cls = 'body' if 'body' in name_by_id.values() else 'enemy'
    rows = []

    def infer_enemy_boxes(frame):
        """Tái lập pseudo-label harvest v2: class 'enemy', conf>=0.35, vm-gate + min-size."""
        Hf, Wf = frame.shape[:2]
        dets = onnx_infer_all(sess, inp_name, frame, imgsz, 0.35, 0.5)
        out = []
        for cid, cf, (x1, y1, x2, y2) in dets:
            if name_by_id.get(cid) != person_cls:
                continue
            x1 = max(0.0, min(x1, Wf)); x2 = max(0.0, min(x2, Wf))
            y1 = max(0.0, min(y1, Hf)); y2 = max(0.0, min(y2, Hf))
            if x2 - x1 < 2 or y2 - y1 < 2:
                continue
            if (y2 - y1) / Hf >= 0.55 and y2 / Hf >= 0.92:   # vm-gate mặc định harvest
                continue
            out.append((cf, (x1, y1, x2, y2)))
        return out

    # ---------- shard helper ----------
    def do_shard(tag, tiles, idx_to_label):
        root = AIM / 'dataset_agents' / 'shards' / tag
        n_en = n_junk = n_img_miss = 0
        redetect_mismatch = []
        for k, t in tiles.items():
            lf = idx_to_label.get(k)
            if lf is None:
                continue
            stem = lf[:-4]
            img_p = root / 'images' / (stem + '.png')
            if not img_p.exists():
                n_img_miss += 1
                continue
            v = t.get('verdict')
            lbl_p = root / 'labels' / lf
            kept = []
            if lbl_p.exists():
                Wf, Hf = 1920, 1080
                kept = [yolo_to_xyxy(l, Wf, Hf) for l in lbl_p.read_text().splitlines() if l.strip()]
            frame = cv2.imread(str(img_p))
            if frame is None:
                n_img_miss += 1
                continue
            # box ĐỊCH = label đã prune (chân lý mắt Phát)
            for bb in kept:
                rows.append(dict(source=tag, stem=stem, label='enemy', conf=None,
                                 **box_features(frame, *bb)))
                n_en += 1
            # box RÁC = re-infer trên tile verdict=KHONG (mọi box gốc = rác)
            if v == 'KHONG_phai_dich' and t.get('action') != 'DROP_IMAGE':
                dets = infer_enemy_boxes(frame)
                nb_qa = t.get('n_boxes')
                if nb_qa is not None and len(dets) != nb_qa:
                    redetect_mismatch.append((stem, nb_qa, len(dets)))
                for cf, bb in dets:
                    rows.append(dict(source=tag, stem=stem, label='junk', conf=round(cf, 3),
                                     **box_features(frame, *bb)))
                    n_junk += 1
        print(f'{tag}: enemy {n_en} | junk {n_junk} | img_missing {n_img_miss} '
              f'| redetect≠QA: {len(redetect_mismatch)} {redetect_mismatch[:5]}')

    # dm0703_v2
    root = AIM / 'dataset_agents' / 'shards' / 'dm0703_v2'
    qa = json.load(open(root / 'QA_FINAL_PHAT.json', encoding='utf-8'))
    m = json.load(open(root / 'IDX_LABEL_MAP_reconstructed.json', encoding='utf-8'))
    do_shard('dm0703_v2', qa['tiles'], m)

    # t102_v2 (idx-200 -> sorted labels)
    root = AIM / 'dataset_agents' / 'shards' / 't102_v2'
    qa = json.load(open(root / 'QA_FINAL_PHAT.json', encoding='utf-8'))
    lbls = sorted(p.name for p in (root / 'labels').glob('*.txt'))
    m = {str(200 + i): lbls[i] for i in range(len(lbls))}
    do_shard('t102_v2', qa['tiles'], m)

    # GOLD pilot88
    g = json.load(open(AIM / 'outputs' / 'phieu_duyet_dau' / 'GOLD_pilot88_phat.json', encoding='utf-8'))
    n_en = n_junk = 0
    for t in g['tiles']:
        frame = cv2.imread(t['src_image'])
        if frame is None:
            print('GOLD missing img:', t['src_image'])
            continue
        lab = 'enemy' if t['is_enemy'] else 'junk'
        rows.append(dict(source='gold_' + t['source'], stem=Path(t['src_image']).stem,
                         label=lab, conf=None, **box_features(frame, *t['body_xyxy'])))
        if t['is_enemy']: n_en += 1
        else: n_junk += 1
    print(f'GOLD: enemy {n_en} | junk {n_junk}')

    import csv
    cols = list(rows[0].keys())
    with open(OUT / 'calib_boxes.csv', 'w', newline='', encoding='utf-8') as f:
        wtr = csv.DictWriter(f, fieldnames=cols)
        wtr.writeheader()
        wtr.writerows(rows)
    print(f'-> {OUT / "calib_boxes.csv"}  ({len(rows)} boxes)')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--build', action='store_true')
    ap.add_argument('--onnx', default=str(AIM / 'best.onnx'))
    args = ap.parse_args()
    if args.build:
        build(args)


if __name__ == '__main__':
    main()
