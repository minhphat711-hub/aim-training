#!/usr/bin/env python3
r"""
enemy_gate.py — ENEMY-GATE v1: xếp-hàng-đợi box địch-vs-rác cho pipeline dataset (2026-07-04).

⚠ GATE CHỈ XẾP HÀNG ĐỢI (likely_enemy vs review) — KHÔNG tự quyết nhãn. Mắt Phát tối cao.

Hiệu chuẩn trên 330 box nhãn mắt-Phát 07-04 (160 địch / 170 rác):
  - dm0703_v2 QA_FINAL_PHAT (116 địch từ label prune + 72 rác tái lập re-inference, khớp QA 100%)
  - t102_v2 QA_FINAL_PHAT (7 địch / 34 rác)
  - GOLD_pilot88_phat (37 địch / 64 rác, dm+ranked+t100)
Kết quả (likely_enemy queue): precision 0.907 [0.85-0.94] · recall 0.856 [0.79-0.90]
  per-source: dm0703_v2 prec .940 / gold_dm 1.0 / gold_ranked .750 / t102 .778
  (ranked yếu hơn: đồng đội + tường vàng Ascent — vẫn hơn hẳn base-rate 24%).
Chi tiết fit: outputs/enemy_gate/ENEMY_GATE_V1_REPORT.md + calib_boxes.csv (enemy_gate_fit.py).

BÀI HỌC v0 (ledger yellow-gate-v0, RỚT): HSV strict frac-cả-box KHÔNG tách (địch xa viền bị
nén mất S; overlap hoàn toàn). V1 khác chỗ:
  (a) yellow đo bằng CẤU TRÚC: y_core_frac (vàng trong lõi 50%×50% box — viền silhouette + tay/súng
      địch nằm TRONG lõi; rác = vật tối trên nền tường vàng → vàng dạt rìa, lõi rỗng)
      + y_sat_p90 (viền địch bão hòa cao; texture map nhạt hơn).
  (b) hình-học: aspect h/w ∈ [1.5, 4.5], h_px ≥ 30 (sàn size), h_n ≤ 0.30.
  (c) vị-trí: loại vùng HUD (minimap trái-trên, killfeed phải-trên, dải đáy) + gun-zone
      (giữa-dưới màn, box to = skin súng mình — FP-mode #1 audit 07-04).
FN đã biết (chấp nhận → rơi vào review, KHÔNG mất): địch xa h<35px viền vàng bị nén mất hẳn.

Dùng: from enemy_gate import gate_box, blob_rescue, GATE_VERSION
"""
import numpy as np

GATE_VERSION = 'enemy-gate-v1 (fit 2026-07-04, 330 box mắt-Phát)'
GATE_VERSION_V2 = 'enemy-gate-v2 (re-fit 2026-07-06, sat_p90 conditional + h_n nới; GATE_V2_FIT_2026-07-06.md)'

# --- ngưỡng đã fit (grid search, ràng buộc precision; enemy_gate_fit.py) ---
TH = dict(
    core_frac=0.03,     # vàng-loose trong lõi 50%×50% box
    sat_p90=110,        # p90 saturation của pixel vàng-loose (crop mở rộng 15%)
    aspect_min=1.5, aspect_max=4.5,
    h_px_min=30, h_n_max=0.30,
)
# --- v2 (2026-07-06, re-fit trên 330 box calib; GATE_V2_FIT_2026-07-06.md) ---
# Vá đúng 2 thủ phạm FN held-out WAVE2 §1b (KHÔNG thêm feature):
#  (1) sat_p90: v1 LOẠI-cứng → v2 CÓ-ĐIỀU-KIỆN — chỉ loại khi core cũng RỖNG vàng
#      (< sat_core_guard). Địch skin-sáng/muzzle-flash có sat cao nhưng lõi CÓ silhouette →
#      giữ. In-sample: sat_p90-FN 20→8, rec CORE .844→.929, prec .937→.916 (>.85 sàn).
#  (2) h_n_max 0.30→0.42: nới cho địch full-body GẦN (dm0703e). Fit-set KHÔNG có địch h_n>0.28
#      → nới này = knob-hiệu-chuẩn cho ca held-out, giá in-sample = +1 junk (prec vẫn .916).
#      Cần rộng hơn cho địch cực-gần thì bơm cap này (đọc GATE_V2_FIT §5).
TH_V2 = dict(TH, h_n_max=0.42, sat_core_guard=0.03)
# HSV vàng-loose (OpenCV H 0-179) — nới hẳn so v0 strict (22-38,S>110,V>140 đã RỚT)
YELLOW_H = (15, 45)
YELLOW_S_MIN = 50
YELLOW_V_MIN = 90


def _yellow_mask(hsv):
    H, S, V = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    return (H >= YELLOW_H[0]) & (H <= YELLOW_H[1]) & (S >= YELLOW_S_MIN) & (V >= YELLOW_V_MIN)


def in_hud_zone(cx_n, cy_n, y1_n):
    """Minimap trái-trên / killfeed phải-trên / scoreboard đỉnh / dải HUD đáy."""
    if cx_n < 0.17 and cy_n < 0.30:
        return True
    if cx_n > 0.72 and cy_n < 0.30:
        return True
    if cy_n < 0.08:            # scoreboard chân dung agent chạy ngang đỉnh màn
        return True
    if y1_n > 0.80:
        return True
    return False


def in_gun_zone(cx_n, cy_n, h_n):
    """Giữa-dưới màn + box to = skin súng MÌNH (FP-mode #1 audit dm0703_v2)."""
    return cy_n > 0.68 and 0.30 < cx_n < 0.70 and h_n > 0.12


def gate_box(frame_bgr, xyxy, version='v1'):
    """Chấm 1 box → (tier, feat). tier ∈ {'likely_enemy','review'} — CHỈ hàng-đợi, không quyết.

    version: 'v1' (mặc định, giữ nguyên) | 'v2' (sat_p90 có-điều-kiện + h_n nới — GATE_V2_FIT).
    feat: dict các giá trị đo được + 'reasons' (list điều-kiện RỚT, rỗng nếu likely).
    """
    th = TH_V2 if version == 'v2' else TH
    import cv2
    Hf, Wf = frame_bgr.shape[:2]
    x1, y1, x2, y2 = xyxy
    x1 = max(0, min(int(round(x1)), Wf - 1)); x2 = max(x1 + 1, min(int(round(x2)), Wf))
    y1 = max(0, min(int(round(y1)), Hf - 1)); y2 = max(y1 + 1, min(int(round(y2)), Hf))
    w, h = x2 - x1, y2 - y1
    aspect = h / w
    h_n = h / Hf
    cx_n = (x1 + x2) / 2 / Wf; cy_n = (y1 + y2) / 2 / Hf; y1_n = y1 / Hf

    mx, my = max(3, int(0.15 * w)), max(3, int(0.15 * h))
    ex1, ey1 = max(0, x1 - mx), max(0, y1 - my)
    ex2, ey2 = min(Wf, x2 + mx), min(Hf, y2 + my)
    hsv = cv2.cvtColor(frame_bgr[ey1:ey2, ex1:ex2], cv2.COLOR_BGR2HSV)
    m = _yellow_mask(hsv)
    bx1, by1, bx2, by2 = x1 - ex1, y1 - ey1, x2 - ex1, y2 - ey1
    ca, cb = by1 + int(0.25 * h), by2 - int(0.25 * h)
    cc, cd = bx1 + int(0.25 * w), bx2 - int(0.25 * w)
    core = m[max(0, ca):max(0, cb), max(0, cc):max(0, cd)]
    core_frac = float(core.sum()) / max(1, core.size)
    n_yellow = int(m.sum())
    sat_p90 = float(np.percentile(hsv[:, :, 1][m], 90)) if n_yellow >= 8 else 0.0

    reasons = []
    if core_frac < th['core_frac']: reasons.append('core_frac')
    if version == 'v2':
        # sat có-điều-kiện: chỉ loại khi lõi CŨNG rỗng vàng (junk texture-trên-tường-vàng);
        # địch skin-sáng/muzzle-flash có core_frac đủ → giữ dù sat thấp.
        if sat_p90 < th['sat_p90'] and core_frac < th['sat_core_guard']:
            reasons.append('sat_p90')
    else:
        if sat_p90 < th['sat_p90']: reasons.append('sat_p90')
    if not (th['aspect_min'] <= aspect <= th['aspect_max']): reasons.append('aspect')
    if h < th['h_px_min']: reasons.append('h_px')
    if h_n > th['h_n_max']: reasons.append('h_n')
    if in_hud_zone(cx_n, cy_n, y1_n): reasons.append('hud_zone')
    if in_gun_zone(cx_n, cy_n, h_n): reasons.append('gun_zone')

    tier = 'likely_enemy' if not reasons else 'review'
    feat = dict(core_frac=round(core_frac, 4), sat_p90=round(sat_p90, 1),
                aspect=round(aspect, 2), h_px=h, h_n=round(h_n, 4),
                cx_n=round(cx_n, 4), cy_n=round(cy_n, 4), n_yellow=n_yellow,
                reasons=reasons)
    return tier, feat


# --- rescue v2 (v1-blob loose RỚT khi test: 118/120 frame t102 có candidate = lụt hàng đợi;
#     map tông cát/đỏ đầy vàng môi trường). Chữ ký cứu được: ĐỐM VÀNG TƯƠI TRÊN THÂN TỐI —
#     ground-truth dropimg_438.12 (địch model sót, mắt-Fable xác nhận): blob địch dark_frac 0.71,
#     MỌI blob môi trường cùng frame ≤ 0.31. Model conf 0.08 vẫn mù ca này → màu là đường duy nhất.
RESCUE = dict(
    h_hue=(15, 50), s_min=60, v_min=150,   # vàng TƯƠI (viền địch V cao; S nén còn 60-106 ở xa)
    area_min=12, h_min=8, h_max_n=0.20,    # rescue nhắm địch NHỎ model sót
    aspect=(0.8, 6.0),
    dark_v=70, dark_frac_min=0.45,         # lõi tối quanh đốm = thân người
    budget_max=0.08,                       # >8% màn là vàng-tươi → map/pha bất khả, bỏ + log
    # v1.2 (07-04 đêm, MẮT PHÁT chốt phiếu C: "không có địch"): góc PHẢI-DƯỚI = skin súng
    # viewmodel của Phát (259/341 blob t100 dồn cụm tĩnh ở đây; gun-zone cũ 0.30-0.70 không che
    # vì súng cầm lệch phải). Blob-channel bỏ vùng này — địch to đứng đó đã có model/kênh A lo.
    vm_skip=(0.62, 0.62),                  # cx_n > [0] và cy_n > [1] → bỏ
)


def blob_rescue(frame_bgr, max_cands=3):
    """Quét blob vàng-tươi-trên-thân-tối CẢ FRAME để vớt địch model bỏ sót (frame no_detection).

    Trả (cands, note): cands = list (xyxy, feat) CANDIDATE — hàng-đợi mắt, KHÔNG phải nhãn.
    note != None khi frame bị bỏ (budget vàng vượt trần — không quét được, KHÔNG im lặng).
    """
    import cv2
    Hf, Wf = frame_bgr.shape[:2]
    hsv = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV)
    H, S, V = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    m = ((H >= RESCUE['h_hue'][0]) & (H <= RESCUE['h_hue'][1]) &
         (S >= RESCUE['s_min']) & (V >= RESCUE['v_min'])).astype(np.uint8)
    budget = float(m.mean())
    if budget > RESCUE['budget_max']:
        return [], f'rescue_skipped: yellow-budget {budget:.1%} > {RESCUE["budget_max"]:.0%}'
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((11, 7), np.uint8))
    n, lab, stats, _ = cv2.connectedComponentsWithStats(m, 8)
    cands = []
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if area < RESCUE['area_min'] or h < RESCUE['h_min'] or h / Hf > RESCUE['h_max_n']:
            continue
        if not (RESCUE['aspect'][0] <= h / max(1, w) <= RESCUE['aspect'][1]):
            continue
        cx_n = (x + w / 2) / Wf; cy_n = (y + h / 2) / Hf; y1_n = y / Hf
        if in_hud_zone(cx_n, cy_n, y1_n) or in_gun_zone(cx_n, cy_n, h / Hf):
            continue
        if cx_n > RESCUE['vm_skip'][0] and cy_n > RESCUE['vm_skip'][1]:
            continue                        # v1.2: viewmodel súng-mình (mắt Phát chốt phiếu C)
        # thân tối quanh đốm (bbox nới 3px)
        vv = V[max(0, y - 3):y + h + 3, max(0, x - 3):x + w + 3]
        dark_frac = float((vv < RESCUE['dark_v']).mean())
        if dark_frac < RESCUE['dark_frac_min']:
            continue
        sat_p90 = float(np.percentile(S[y:y + h, x:x + w][lab[y:y + h, x:x + w] == i], 90))
        cands.append(((float(x), float(y), float(x + w), float(y + h)),
                      dict(area=int(area), dark_frac=round(dark_frac, 3),
                           sat_p90=round(sat_p90, 1), aspect=round(h / max(1, w), 2),
                           cx_n=round(cx_n, 4), cy_n=round(cy_n, 4))))
    cands.sort(key=lambda c: -(c[1]['dark_frac'] * c[1]['area']))
    return cands[:max_cands], None
