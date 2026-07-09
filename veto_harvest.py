#!/usr/bin/env python3
r"""
veto_harvest.py — gat crop Veto (t103 ~376s) vao agent_gallery/Veto/ + render sheet duyet.
Box = detector Body box per-frame, pad 30%. Chi 6 frame da chon (da/cu-ly/tu-the).
Phat-final 07-07: nhan vat @376.55s = VETO (lat vision-Killjoy; may nham vien-vang thanh jacket-vang).
"""
import os, json, shutil
import cv2

VIDEO = r'D:\AIM\vod dm\2026-07-05 20-59-09.mp4'
OUT = r'D:\AIM\outputs\agent_coverage\VETO_HUNT_t103_376'
FDIR = os.path.join(OUT, 'frames')
GAL = r'D:\AIM\dataset_agents\agent_gallery\Veto'
GIDX = r'D:\AIM\dataset_agents\agent_gallery\gallery_index.jsonl'
os.makedirs(GAL, exist_ok=True)

# per-frame Body box (x1,y1,x2,y2) from detector table (conf>=0.10) + pose note
# t, xyxy, pose/angle note
PICKS = [
    ('376.00', (1320, 516, 1352, 603), 'phai-man, dung thang, full-body, KHONG flash'),
    ('376.10', (1389, 522, 1427, 608), 'phai-man, goc hoi khac, dung combat'),
    ('376.30', (1009, 522, 1036, 599), 'giua-man, combat-pose sach'),
    ('376.40', ( 949, 529,  979, 608), 'giua-man, dung sach'),
    ('376.90', ( 950, 533,  978, 616), 'giua-man, van dung (sau nhieu phat ban)'),
    ('377.00', ( 937, 539,  963, 618), 'muzzle-flash pose (dong, khac tu the)'),
]

def pad_box(x1, y1, x2, y2, W, H, pad=0.30):
    bw, bh = x2 - x1, y2 - y1
    px, py = bw * pad, bh * pad
    return (max(0, int(x1 - px)), max(0, int(y1 - py)),
            min(W, int(x2 + px)), min(H, int(y2 + py)))

def norm_xywh_to_xyxy():
    pass

saved = []
idx_rows = []
for t, box, note in PICKS:
    fp = os.path.join(FDIR, f'f_{t}.png')
    img = cv2.imread(fp)
    if img is None:
        print('MISS', fp); continue
    H, W = img.shape[:2]
    x1, y1, x2, y2 = pad_box(*box, W=W, H=H, pad=0.30)
    crop = img[y1:y2, x1:x2]
    stem = f't103_eg2_veto_{t.replace(".", "")}'
    op = os.path.join(GAL, stem + '.png')
    cv2.imwrite(op, crop)
    saved.append((t, op, (x1, y1, x2, y2), note))
    idx_rows.append({
        'agent': 'Veto', 'shard': 't103_eg2', 'stem': stem, 'box': 0,
        'xyxy': [x1, y1, x2, y2],
        'who': 'phat-final 07-07',
        'note': f'tape 2026-07-05 20-59-09 (t103) @{t}s; pad30% quanh detector-body-box; '
                f'{note}; lat vision-Killjoy (bay vien-vang); Veto=dau troc/rau+so-mi trang+jacket den+mat cyan'
    })
    print('SAVED', op, (x1, y1, x2, y2))

# append gallery_index
with open(GIDX, 'a', encoding='utf-8') as f:
    for r in idx_rows:
        f.write(json.dumps(r, ensure_ascii=False) + '\n')
print(f'\n[gallery_index] +{len(idx_rows)} dong Veto -> {GIDX}')

# ---- render sheet: tile crops >=400px wide, caption t + note ----
from PIL import Image, ImageDraw, ImageFont
try:
    font = ImageFont.truetype('arialbd.ttf', 22)
    fsm = ImageFont.truetype('arial.ttf', 16)
except Exception:
    font = ImageFont.load_default(); fsm = font

TILE_W = 420
tiles = []
for t, op, xyxy, note in saved:
    im = Image.open(op).convert('RGB')
    scale = TILE_W / im.width
    im2 = im.resize((TILE_W, int(im.height * scale)), Image.LANCZOS)
    tiles.append((t, im2, note))

cols = 3
rows_n = (len(tiles) + cols - 1) // cols
cell_h = max(im.height for _, im, _ in tiles) + 70
SHEET_W = cols * (TILE_W + 20) + 20
SHEET_H = rows_n * cell_h + 90
sheet = Image.new('RGB', (SHEET_W, SHEET_H), (24, 26, 30))
d = ImageDraw.Draw(sheet)
d.text((20, 14), 'VETO — t103 @376.0-377.0s  (Phat-final 07-07: lat vision-Killjoy, bay VIEN-VANG)',
       fill=(240, 210, 90), font=font)
d.text((20, 44), 'Chu ky Veto: dau troc/rau + so-mi TRANG + jacket DEN + mat CYAN.  Vang = VIEN highlight dich, KHONG phai jacket.',
       fill=(200, 200, 200), font=fsm)
for i, (t, im2, note) in enumerate(tiles):
    r, c = divmod(i, cols)
    x = 20 + c * (TILE_W + 20)
    y = 80 + r * cell_h
    sheet.paste(im2, (x, y))
    d.text((x, y + im2.height + 4), f'{t}s  {note[:46]}', fill=(230, 230, 230), font=fsm)
sheet_path = os.path.join(OUT, 'VETO_gallery_sheet.png')
sheet.save(sheet_path)
print('[sheet]', sheet_path)
