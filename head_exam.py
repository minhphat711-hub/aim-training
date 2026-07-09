#!/usr/bin/env python3
r"""
head_exam.py — CHẤM HEAD per-item + per-agent cho MODULE THI HEAD (C5, exam v34).

Đo đúng mục tiêu Phát "box head chuẩn 100%": model (Body+Head) infer trên frame gold →
so lớp HEAD detect với head-gold-box.

Mỗi item: head_detect(có/không) · IoU(head_det, head_gold) · dx_center(px) · body_iou(sanity).
  - "head_hit" = có ≥1 Head-det khớp body-gold (Head-det tâm nằm trong body-gold) VÀ IoU với
    head-gold ≥ --iou (mặc định 0.30). Ghép Head-det = IoU cao nhất với head-gold.
Per-agent: n · head_recall(% hit) · IoU trung vị · dx trung vị. Per-tier + tổng.

CPU-only, deterministic (CPUExecutionProvider — luật exam). Đọc detections có sẵn từ
--dets-jsonl {stem: [[cls,conf,x1,y1,x2,y2],...]} NẾU có (khỏi infer lại, đảm bảo trùng
nửa-incumbent); else tự infer từ frame shard bằng --onnx.

Chạy (infer CPU lô nhỏ):
  $env:PYTHONUTF8=1; & D:\AIM\.venv\Scripts\python.exe D:\AIM\tools\head_exam.py `
    --onnx D:\AIM\best.onnx --label v33r
Chạy (dùng dets có sẵn):
  ... head_exam.py --dets-jsonl <path> --label <tag>
"""
import argparse, json, statistics, sys
from collections import defaultdict
from pathlib import Path

import numpy as np

AIM = Path(r'D:\AIM')
sys.path.insert(0, str(AIM / 'tools'))
from agent_harvest import letterbox, onnx_infer_all, load_model  # noqa: E402 (reuse CPU infer)

GOLD_DIR = AIM / 'outputs' / 'exam_v34' / 'head_gold'
SHARDS = AIM / 'dataset_agents' / 'shards'


def iou(a, b):
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


def center(b):
    return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)


def resolve_frame(it):
    """Đường frame PNG cho item (tier A = train_pool src; tier B = shard image)."""
    if it['tier'] == 'A_pilot88':
        # src_image trong GOLD json — tra lại
        return None  # A dùng dets-jsonl hoặc infer theo src (xử ở loader)
    # shard = stem bỏ đuôi _NNNNNNNN (stem tự mã hoá shard — tape+'_eg2' SAI cho
    # dm0703_v2/t100_eg1/t102_eg1/... → 17/74 no_frame, vụ 07-08); fallback lệ cũ rồi glob
    stem = it['stem']
    for p in (SHARDS / stem.rsplit('_', 1)[0] / 'images' / (stem + '.png'),
              SHARDS / (it['tape'] + '_eg2') / 'images' / (stem + '.png')):
        if p.exists():
            return p
    return next(SHARDS.glob(f'*/images/{stem}.png'), None)


def score_item(it, dets, iou_th):
    """dets = list (cls, conf, (x1,y1,x2,y2)). Trả kết quả chấm 1 item."""
    body_g = it['body_xyxy']
    head_g = it['head_gold_xyxy']
    bcx, bcy = center(body_g)
    # Head-det: cls==1, tâm nằm trong body-gold (ghép đúng địch của item)
    heads = [d[2] for d in dets if d[0] == 1
             and body_g[0] - 5 <= center(d[2])[0] <= body_g[2] + 5
             and body_g[1] - 5 <= center(d[2])[1] <= body_g[3] + 5]
    if not heads:
        return dict(head_detect=False, head_hit=False, iou=0.0, dx=None,
                    n_head_det=len([d for d in dets if d[0] == 1]))
    best = max(heads, key=lambda h: iou(h, head_g))
    io = iou(best, head_g)
    hcx, hcy = center(best)
    gcx, gcy = center(head_g)
    dx = ((hcx - gcx) ** 2 + (hcy - gcy) ** 2) ** 0.5
    return dict(head_detect=True, head_hit=io >= iou_th, iou=round(io, 4),
                dx=round(dx, 2), n_head_det=len(heads))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--onnx', default=None, help='infer CPU nếu không có --dets-jsonl')
    ap.add_argument('--dets-jsonl', default=None, help='{stem: [[cls,conf,x1,y1,x2,y2],...]}')
    ap.add_argument('--label', required=True, help='nhãn model đang chấm (vd v33r)')
    ap.add_argument('--iou', type=float, default=0.30, help='ngưỡng IoU head_hit')
    ap.add_argument('--conf', type=float, default=0.25)
    ap.add_argument('--nms', type=float, default=0.50)
    ap.add_argument('--gold', default=str(GOLD_DIR / 'head_gold.jsonl'))
    ap.add_argument('--out', default=None)
    a = ap.parse_args()

    items = [json.loads(l) for l in open(a.gold, encoding='utf-8') if l.strip()]

    # self-check: mọi frame tier-B phải resolve được (tier A đi đường src_image riêng)
    missing = [it['id'] for it in items if it['tier'] != 'A_pilot88' and resolve_frame(it) is None]
    if missing:
        print(f'[WARN] {len(missing)} item KHÔNG resolve được frame: {missing}', file=sys.stderr)
    else:
        print(f'[frames] resolve OK (tier-B đủ, {len(items)} item)', file=sys.stderr)

    dets_cache = {}
    if a.dets_jsonl:
        dets_cache = json.load(open(a.dets_jsonl, encoding='utf-8'))

    sess = inp_name = imgsz = None
    if a.onnx and not a.dets_jsonl:
        import cv2
        sess, inp_name, imgsz, names, meta = load_model(a.onnx, 'Body,Head', gpu=False)
        print(f'[model] imgsz={imgsz} names={names} providers={sess.get_providers()}', file=sys.stderr)

    results = []
    for it in items:
        stem = it['stem']
        if stem in dets_cache:
            raw = dets_cache[stem]
            dets = [(int(d[0]), float(d[1]), (float(d[2]), float(d[3]), float(d[4]), float(d[5])))
                    for d in raw]
        elif sess is not None:
            import cv2
            # frame: tier A src từ GOLD json src_image; tier B = shard image
            if it['tier'] == 'A_pilot88':
                g = json.load(open(AIM / 'outputs' / 'phieu_duyet_dau' / 'GOLD_pilot88_phat.json',
                                   encoding='utf-8'))
                idx = int(it['id'].rsplit('_', 1)[1])
                fp = next((Path(t['src_image']) for t in g['tiles'] if t['idx'] == idx), None)
            else:
                fp = resolve_frame(it)
            if fp is None or not fp.exists():
                results.append((it, dict(head_detect=False, head_hit=False, iou=0.0,
                                         dx=None, n_head_det=0, err='no_frame')))
                continue
            img = cv2.imread(str(fp))
            dets = onnx_infer_all(sess, inp_name, img, imgsz, a.conf, a.nms)
        else:
            print('cần --onnx hoặc --dets-jsonl', file=sys.stderr)
            sys.exit(2)
        results.append((it, score_item(it, dets, a.iou)))

    # ── report ──
    def agg(rows):
        n = len(rows)
        hits = sum(1 for _, r in rows if r['head_hit'])
        det = sum(1 for _, r in rows if r['head_detect'])
        ious = [r['iou'] for _, r in rows if r['head_detect']]
        dxs = [r['dx'] for _, r in rows if r['dx'] is not None]
        return dict(n=n, head_detect=det, head_hit=hits,
                    recall=round(hits / n, 4) if n else 0.0,
                    detect_rate=round(det / n, 4) if n else 0.0,
                    iou_med=round(statistics.median(ious), 4) if ious else None,
                    dx_med=round(statistics.median(dxs), 2) if dxs else None)

    per_agent = defaultdict(list)
    per_tier = defaultdict(list)
    for it, r in results:
        per_agent[it['agent'] or f"(tierA:{it['tape']})"].append((it, r))
        per_tier[it['tier']].append((it, r))

    overall = agg(results)
    report = dict(label=a.label, iou_th=a.iou, conf=a.conf, nms=a.nms,
                  n_item=len(results), overall=overall,
                  per_tier={k: agg(v) for k, v in sorted(per_tier.items())},
                  per_agent={k: agg(v) for k, v in sorted(per_agent.items())},
                  per_item=[dict(id=it['id'], agent=it['agent'], tier=it['tier'], **r)
                            for it, r in results])

    out = Path(a.out) if a.out else GOLD_DIR / f'head_score_{a.label}.json'
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding='utf-8')

    o = overall
    print(f"\n=== HEAD-SCORE [{a.label}] (IoU≥{a.iou}) ===")
    print(f"n={o['n']}  head_recall={o['recall']*100:.1f}%  detect_rate={o['detect_rate']*100:.1f}%  "
          f"IoU_med={o['iou_med']}  dx_med={o['dx_med']}px")
    print('per-tier:')
    for k, v in sorted(per_tier.items()):
        vv = agg(v)
        print(f"  {k:14s} n={vv['n']:2d} recall={vv['recall']*100:5.1f}% "
              f"IoU_med={vv['iou_med']} dx_med={vv['dx_med']}")
    print('per-agent (tier B):')
    for k, v in sorted(per_agent.items()):
        if v[0][0]['tier'] != 'B_r3_goldref':
            continue
        vv = agg(v)
        print(f"  {k:10s} n={vv['n']} hit={vv['head_hit']}/{vv['n']} "
              f"IoU_med={vv['iou_med']} dx_med={vv['dx_med']}")
    print(f'-> {out}')


if __name__ == '__main__':
    main()
