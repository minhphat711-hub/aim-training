#!/usr/bin/env python3
r"""veto_zoom.py — crop + upscale enemy region across frames so vision can read the character."""
import sys, os
import cv2
import numpy as np

outdir = r'D:\AIM\outputs\agent_coverage\VETO_HUNT_t103_376'
fdir = os.path.join(outdir, 'frames')

# (t, cx, cy, half-width, half-height) region around the detected body, generous pad
# body dets roughly x 930-1000, y 510-690 near center; on right at 376.0 ~1320.
JOBS = [
    ('376.00', 1336, 560, 130, 170),
    ('376.10', 1408, 565, 130, 170),
    ('376.20', 1426, 567, 130, 170),
    ('376.30', 1022, 560, 130, 175),
    ('376.40',  964, 568, 130, 175),
    ('376.50',  948, 648, 130, 175),
    ('376.60',  963, 563, 130, 175),
    ('376.70',  961, 572, 130, 175),
    ('376.80',  976, 588, 130, 175),
    ('376.90',  964, 574, 130, 175),
    ('377.00',  950, 578, 130, 175),
]

def crop_up(t, cx, cy, hw, hh, scale=4):
    p = os.path.join(fdir, f'f_{t}.png')
    img = cv2.imread(p)
    if img is None:
        return None
    H, W = img.shape[:2]
    x1, y1 = max(0, cx-hw), max(0, cy-hh)
    x2, y2 = min(W, cx+hw), min(H, cy+hh)
    crop = img[y1:y2, x1:x2]
    up = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    op = os.path.join(outdir, f'zoom_{t}.png')
    cv2.imwrite(op, up)
    return op

for j in JOBS:
    p = crop_up(*j)
    print(p)
