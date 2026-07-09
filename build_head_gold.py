#!/usr/bin/env python3
r"""
build_head_gold.py — dựng bộ GOLD-HEAD per-agent cho MODULE THI HEAD (C5, exam v34).

Gold = ca mắt-Phát chấm head "đẹp/quá đẹp/chuẩn" → head-box CHUẨN.
Hai nguồn (tier):
  A. pilot88  : 18 tile DM enemy trong GOLD_pilot88_phat.json = head_xyxy PHÁT vẽ tay (px thật,
                Phát CHAT-DUYỆT 07-04). Ground-truth mạnh nhất, agent-agnostic.
  B. R3 gold-ref: 21 ca §3 HEAD_CALIB (Phát ratify DEP) → body-box từ shard label + head-box =
                head_layer.head_from_body(body, agent) (C1/ADJ đã được mắt Phát xác nhận đẹp/ratify).

Xuất: outputs/exam_v34/head_gold/head_gold.jsonl (1 item/dòng) + crops/<item_id>.png (frame + box).
Mỗi item: id, tier, agent, tape, stem, img_wh, body_xyxy(px), head_gold_xyxy(px), src.

Chạy: $env:PYTHONUTF8=1; & D:\AIM\.venv\Scripts\python.exe D:\AIM\tools\build_head_gold.py
"""
import json, sys
from pathlib import Path

AIM = Path(r'D:\AIM')
sys.path.insert(0, str(AIM / 'tools'))
from head_layer import head_from_body  # noqa: E402

SHARDS = AIM / 'dataset_agents' / 'shards'
OUT = AIM / 'outputs' / 'exam_v34' / 'head_gold'
CROPS = OUT / 'crops'

# ── Tier B: R3 gold-ref (§3 HEAD_CALIB + R3-đẹp). (agent, shard, stem, note) ──
R3_GOLD = [
    ('Vyse',    'dm0703_v2', 'dm0703_v2_00019229', 'goldref h163 ADJ-verify (Phát chuẩn nhất)'),
    ('KAY/O',   'dm0703_v2', 'dm0703_v2_00025430', 'goldref h129 C1_dat'),
    ('Jett',    't105_eg2',  't105_eg2_00007982',  'R3 t105 o37 CHUẨN (C1 đáp đúng)'),
    ('Neon',    'dms2_eg2',  'dms2_eg2_00043137',  'R3 dms2 o5 quá đẹp'),
    ('Omen',    'dms6_eg2',  'dms6_eg2_00025063',  'R3 dms6 o13 hood+3-mắt-glow'),
    ('Harbor',  't106_eg2',  't106_eg2_00021641',  'R3 t106 o1 đẹp'),
    ('Tejo',    't105_eg2',  't105_eg2_00018886',  'R3 t105 quá đẹp'),
    ('Tejo',    'dms6_eg2',  'dms6_eg2_00028404',  'R3 dms6 o3/o4 quá đẹp'),
    ('Gekko',   'dms1_eg2',  'dms1_eg2_00032025',  'R3 dms1 o2/o3 đẹp'),
    ('Gekko',   'dms7_eg2',  'dms7_eg2_00002556',  'R3 dms7 o2 quá đẹp'),
    ('Deadlock','dms2_eg2',  'dms2_eg2_00011296',  'R3 dms2 o1 đẹp'),
    ('Chamber', 'dms2_eg2',  'dms2_eg2_00021996',  'R3 dms2 o8 đẹp'),
    ('Reyna',   'dms1_eg2',  'dms1_eg2_00017191',  'R3 dms1 o7 đẹp'),
    ('Iso',     't105_eg2',  't105_eg2_00008950',  'R3 t105 o10 đẹp'),
    ('Iso',     'dms1_eg2',  'dms1_eg2_00027729',  'R3 dms1 o4 đẹp'),
    ('Fade',    'dms7_eg2',  'dms7_eg2_00020459',  'R3 dms7 o5 đẹp'),
    ('Veto',    'dms7_eg2',  'dms7_eg2_00028198',  'R3 dms7 o3 đẹp'),
    ('Viper',   'dms6_eg2',  'dms6_eg2_00024013',  'R3 dms6 o9 đẹp'),
    ('Yoru',    'dms6_eg2',  'dms6_eg2_00006631',  'R3 dms6 o7 đẹp'),
    ('Breach',  'dms2_eg2',  'dms2_eg2_00007065',  'R3 dms2 o10 đẹp'),
    ('Neon',    't106_eg2',  't106_eg2_00012376',  'R3 t106 o2 đẹp'),
    ('Cypher',  'dms1_eg2',  'dms1_eg2_00008094',  'R3 dms1 o12 anchor (mild — Cypher hàng hiếm)'),
]


def biggest_body(label_path, W, H):
    """Body box lớn nhất (px xyxy) từ label YOLO shard (class 0). None nếu vắng."""
    best = None
    for ln in label_path.read_text().splitlines():
        p = ln.split()
        if len(p) < 5 or p[0] != '0':
            continue
        cx, cy, w, h = float(p[1]) * W, float(p[2]) * H, float(p[3]) * W, float(p[4]) * H
        box = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
        if best is None or (w * h) > (best[2] - best[0]) * (best[3] - best[1]):
            best = box
    return best


def draw_crop(img_path, body, head, out_png):
    """Crop quanh body (pad 40%) + vẽ body (xám) + head-gold (xanh) → PNG. Best-effort."""
    from PIL import Image, ImageDraw
    im = Image.open(img_path).convert('RGB')
    W, H = im.size
    bx1, by1, bx2, by2 = body
    padx, pady = (bx2 - bx1) * 0.4 + 20, (by2 - by1) * 0.4 + 20
    cx1, cy1 = max(0, int(bx1 - padx)), max(0, int(by1 - pady))
    cx2, cy2 = min(W, int(bx2 + padx)), min(H, int(by2 + pady))
    crop = im.crop((cx1, cy1, cx2, cy2))
    d = ImageDraw.Draw(crop)
    d.rectangle([bx1 - cx1, by1 - cy1, bx2 - cx1, by2 - cy1], outline=(150, 150, 150), width=2)
    d.rectangle([head[0] - cx1, head[1] - cy1, head[2] - cx1, head[3] - cy1],
                outline=(40, 220, 40), width=2)
    crop.save(out_png)


def main():
    from PIL import Image
    CROPS.mkdir(parents=True, exist_ok=True)
    items = []

    # ── Tier A: pilot88 DM enemy (head_xyxy Phát vẽ tay) ──
    # pilot88 có frame trùng harvest 2 shard (dm0703_* == t100_dry_*, cùng body px) → dedup theo
    # (basename-số, body làm-tròn) để 1 ca-thị-giác đếm 1 lần (chống phồng điểm tier A).
    g = json.load(open(AIM / 'outputs' / 'phieu_duyet_dau' / 'GOLD_pilot88_phat.json', encoding='utf-8'))
    seen_a = set()
    for t in g['tiles']:
        if not t['is_enemy'] or t['source'] != 'dm':
            continue
        img_path = Path(t['src_image'])
        if not img_path.exists():
            continue
        frame_num = img_path.stem.rsplit('_', 1)[-1]  # trailing 8-digit frame index
        key = (frame_num, tuple(round(v) for v in t['body_xyxy']))
        if key in seen_a:
            continue
        seen_a.add(key)
        W, H = Image.open(img_path).size
        item_id = f"A_{img_path.stem}_{t['idx']}"
        body = [round(v, 2) for v in t['body_xyxy']]
        head = [round(v, 2) for v in t['head_xyxy']]
        it = dict(id=item_id, tier='A_pilot88', agent=None, tape='dm0703',
                  stem=img_path.stem, img_wh=[W, H], body_xyxy=body, head_gold_xyxy=head,
                  head_src='phat_pixel', src='GOLD_pilot88_phat.json',
                  note='head_xyxy Phát vẽ tay, CHAT-DUYỆT 07-04')
        items.append((it, img_path))

    # ── Tier B: R3 gold-ref (head = C1/ADJ derive, Phát ratify DEP) ──
    for agent, shard, stem, note in R3_GOLD:
        lp = SHARDS / shard / 'labels' / (stem + '.txt')
        ip = SHARDS / shard / 'images' / (stem + '.png')
        if not (lp.exists() and ip.exists()):
            print(f'[skip] {agent} {stem}: label={lp.exists()} img={ip.exists()}', file=sys.stderr)
            continue
        W, H = Image.open(ip).size
        body = biggest_body(lp, W, H)
        if body is None:
            print(f'[skip] {agent} {stem}: no body box', file=sys.stderr)
            continue
        head = head_from_body(*body, agent=agent)
        it = dict(id=f'B_{stem}', tier='B_r3_goldref', agent=agent,
                  tape=shard.replace('_eg2', ''), stem=stem, img_wh=[W, H],
                  body_xyxy=[round(v, 2) for v in body],
                  head_gold_xyxy=[round(v, 2) for v in head],
                  head_src='head_layer.head_from_body(C1/ADJ)', src=f'HEAD_CALIB_R3 §3 · {note}',
                  note=note)
        items.append((it, ip))

    # write jsonl + crops
    with open(OUT / 'head_gold.jsonl', 'w', encoding='utf-8') as f:
        for it, ip in items:
            try:
                draw_crop(ip, it['body_xyxy'], it['head_gold_xyxy'], CROPS / (it['id'] + '.png'))
            except Exception as e:
                print(f"[warn] crop {it['id']}: {e}", file=sys.stderr)
            f.write(json.dumps(it, ensure_ascii=False) + '\n')

    na = sum(1 for it, _ in items if it['tier'] == 'A_pilot88')
    nb = sum(1 for it, _ in items if it['tier'] == 'B_r3_goldref')
    print(f'GOLD-HEAD: {len(items)} item ({na} pilot88-px + {nb} R3-goldref) -> {OUT / "head_gold.jsonl"}')
    # self-check: head bên trong body, w>0 h>0
    bad = 0
    for it, _ in items:
        hx1, hy1, hx2, hy2 = it['head_gold_xyxy']
        bx1, by1, bx2, by2 = it['body_xyxy']
        if not (hx2 > hx1 and hy2 > hy1 and hy1 >= by1 - 2 and hx1 >= bx1 - 2 and hx2 <= bx2 + 2):
            bad += 1
            print(f'[CHECK-FAIL] {it["id"]}: head not sane inside body', file=sys.stderr)
    assert bad == 0, f'{bad} item head-box không hợp lệ'
    print(f'self-check OK: {len(items)}/{len(items)} head-box hợp lệ (trong body, w/h>0)')


if __name__ == '__main__':
    main()
