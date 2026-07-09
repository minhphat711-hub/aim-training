#!/usr/bin/env python3
r"""
agent_gallery.py — SỔ HÌNH DẠNG per-agent (2026-07-04 đêm, lệnh Phát: "tên agent luôn...
lưu lại hình dạng agent, từ đó xác định đầu dễ hơn — mỗi agent một gương mặt kiểu tóc").

Gom crop box ĐỊCH đã có TÊN + nhãn mắt-Phát thành thư viện per-agent:
  dataset_agents/agent_gallery/<Agent>/<shard>_<stem>_bN.png  (crop body, nới 15%)
  dataset_agents/agent_gallery/gallery_index.jsonl            (1 dòng/crop: agent, shard, stem,
                                                               xyxy, who, note)
  dataset_agents/agent_gallery/SHEET_<Agent>.png              (contact-sheet nhìn nhanh hình dạng)

Nguồn seed (nhãn mắt-Phát 07-04):
  - shards/dm0703_v2: QA_FINAL_PHAT tiles có field 'agent' (+ MIXED "dich_dung <Agent>") ×
    label đã prune (box còn lại = địch). Tile dich_dung NHIỀU box + 1 tên → agent gắn '?'
    (không bịa box nào là ai).
  - shards/t102_v2: y hệt.
Ingest thêm về sau: `--ingest <jsonl>` (dòng: {agent, image, xyxy, who, note}) — dùng khi Phát
duyệt phiếu _eg1 xong.

⚠ Gallery = giáo-cụ nhận-dạng (mắt máy đối chiếu khi gọi tên) — KHÔNG phải nhãn train.
Ratio đầu per-agent (head_center_offset...) vẫn TREO như agent_registry v0 — chưa có nhãn Head
thật, KHÔNG bịa từ công thức C1.
Chạy: $env:PYTHONUTF8=1; & D:\AIM\.venv\Scripts\python.exe D:\AIM\tools\agent_gallery.py --seed
"""
import argparse, json, math, re
from pathlib import Path

import numpy as np

AIM = Path(r'D:\AIM')
GAL = AIM / 'dataset_agents' / 'agent_gallery'


def yolo_boxes(lbl_path, W=1920, H=1080):
    out = []
    for ln in lbl_path.read_text().splitlines():
        p = ln.split()
        if len(p) < 5:
            continue
        cx, cy, w, h = float(p[1]) * W, float(p[2]) * H, float(p[3]) * W, float(p[4]) * H
        out.append((cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2))
    return out


def norm_agent(s):
    s = re.sub(r'[^A-Za-z/]', '', s or '').strip()
    return s or None


def tile_agent(t):
    """Tên agent từ record QA (dich_dung có 'agent'; MIXED lấy từ boxes 'dich_dung <X>')."""
    v = t.get('verdict')
    if v == 'dich_dung':
        return norm_agent(t.get('agent'))
    if v == 'MIXED':
        for side, lab in (t.get('boxes') or {}).items():
            m = re.search(r'dich_dung\s+([A-Za-z/]+)', str(lab))
            if m:
                return norm_agent(m.group(1))
    return None


def add_crop(fr, xyxy, agent, shard, stem, bi, who, note, index_f):
    import cv2
    x1, y1, x2, y2 = [int(round(v)) for v in xyxy]
    w, h = x2 - x1, y2 - y1
    mx, my = max(4, int(0.15 * w)), max(4, int(0.15 * h))
    crop = fr[max(0, y1 - my):min(fr.shape[0], y2 + my), max(0, x1 - mx):min(fr.shape[1], x2 + mx)]
    if crop.size == 0:
        return False
    d = GAL / agent
    d.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(d / f'{shard}_{stem}_b{bi}.png'), crop)
    index_f.write(json.dumps(dict(agent=agent, shard=shard, stem=stem, box=bi,
                                  xyxy=[round(v, 1) for v in xyxy], who=who, note=note)) + '\n')
    return True


def seed(index_f):
    import cv2
    n_ok = n_multi = 0
    for shard in ('dm0703_v2', 't102_v2'):
        root = AIM / 'dataset_agents' / 'shards' / shard
        qa = json.load(open(root / 'QA_FINAL_PHAT.json', encoding='utf-8'))
        if shard == 'dm0703_v2':
            m = json.load(open(root / 'IDX_LABEL_MAP_reconstructed.json', encoding='utf-8'))
        else:
            lbls = sorted(p.name for p in (root / 'labels').glob('*.txt'))
            m = {str(200 + i): lbls[i] for i in range(len(lbls))}
        for k, t in qa['tiles'].items():
            ag = tile_agent(t)
            if not ag:
                continue
            lf = m.get(k)
            if not lf or not (root / 'labels' / lf).exists():
                continue
            stem = lf[:-4]
            fr = cv2.imread(str(root / 'images' / (stem + '.png')))
            if fr is None:
                continue
            boxes = yolo_boxes(root / 'labels' / lf)
            multi = len(boxes) > 1
            for bi, bb in enumerate(boxes):
                tag = ag + ('_unsure' if multi else '')  # nhiều box 1 tên: không bịa box nào là ai
                if add_crop(fr, bb, tag, shard, stem, bi, 'phat (QA_FINAL 07-04)',
                            t.get('note'), index_f):
                    n_ok += 1
                    n_multi += int(multi)
    print(f'seed: {n_ok} crop ({n_multi} thuộc tile đa-box → agent gắn "?")')


def sheets():
    import cv2
    CW, CH = 150, 200
    for d in sorted(GAL.iterdir()):
        if not d.is_dir():
            continue
        imgs = sorted(d.glob('*.png'))
        if not imgs:
            continue
        cols = min(10, max(4, math.ceil(math.sqrt(len(imgs)))))
        rows = math.ceil(len(imgs) / cols)
        canvas = np.full((rows * CH + 36, cols * CW, 3), 25, np.uint8)
        cv2.putText(canvas, f'{d.name}  (n={len(imgs)})', (8, 26),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 255), 2)
        for i, p in enumerate(imgs):
            im = cv2.imread(str(p))
            if im is None:
                continue
            r, c = divmod(i, cols)
            s = min((CW - 6) / im.shape[1], (CH - 8) / im.shape[0])
            im2 = cv2.resize(im, (max(1, int(im.shape[1] * s)), max(1, int(im.shape[0] * s))),
                             interpolation=cv2.INTER_NEAREST if s > 1 else cv2.INTER_AREA)
            hh, ww = im2.shape[:2]
            canvas[36 + r * CH:36 + r * CH + hh, c * CW + 3:c * CW + 3 + ww] = im2
        cv2.imwrite(str(GAL / f'SHEET_{d.name}.png'), canvas)
    print('sheets ->', GAL)


def ingest(path, index_f):
    import cv2
    n = 0
    for ln in Path(path).read_text(encoding='utf-8').splitlines():
        r = json.loads(ln)
        fr = cv2.imread(r['image'])
        if fr is None:
            print('MISS img:', r['image'])
            continue
        stem = Path(r['image']).stem
        if add_crop(fr, r['xyxy'], norm_agent(r['agent']), r.get('shard', '?'), stem,
                    r.get('box', 0), r.get('who', '?'), r.get('note'), index_f):
            n += 1
    print(f'ingest: {n} crop')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--seed', action='store_true', help='gom từ QA_FINAL dm0703_v2 + t102_v2')
    ap.add_argument('--ingest', default=None, help='jsonl {agent,image,xyxy,who,note}')
    ap.add_argument('--sheets', action='store_true', help='render contact-sheet per-agent')
    args = ap.parse_args()
    GAL.mkdir(parents=True, exist_ok=True)
    with open(GAL / 'gallery_index.jsonl', 'a', encoding='utf-8') as f:
        if args.seed:
            seed(f)
        if args.ingest:
            ingest(args.ingest, f)
    if args.seed or args.sheets or args.ingest:
        sheets()


if __name__ == '__main__':
    main()
