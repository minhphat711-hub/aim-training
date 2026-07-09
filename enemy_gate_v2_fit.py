#!/usr/bin/env python3
r"""
enemy_gate_v2_fit.py — re-fit ENEMY-GATE v2 on the calib_boxes.csv pool (2026-07-06).

Goal (Phat 07-06): fix the two held-out FN culprits WAVE2_REPORT §1b named —
  (1) sat_p90 rejects bright-skin / muzzle-flash enemies (FN #1, >=4 tapes)
  (2) h_n<=0.30 rejects close full-body enemies (dm0703e 1509/1559)
WITHOUT adding new features and WITHOUT dropping precision below ~.85.

Data: outputs/enemy_gate/calib_boxes.csv (330 box, eye-Phat labels).
  - gold_ranked (80 box, ranked t74r/t75r) carries teammate-FP risk (CANON §C-SCOPE 07-06)
    -> reported SEPARATELY as a low-trust holdout, NOT pooled into the headline fit metric.
Held-out wave-2 is NOT re-fittable per-box (WAVE2_REPORT stores only aggregate FN counts,
  no box-level feature jsonl was persisted). We report v1-vs-v2 on the in-sample pool and
  cross-check the fix against the report's stated per-tape FN mechanism (sat_p90 / h_n share).

Run: $env:PYTHONUTF8=1; & D:\AIM\.venv\Scripts\python.exe D:\AIM\tools\enemy_gate_v2_fit.py
"""
import csv
from pathlib import Path

CSV = Path(r'D:\AIM\outputs\enemy_gate\calib_boxes.csv')

# v1 thresholds (from enemy_gate.py TH) — reproduced here to score in-sample.
V1 = dict(core_frac=0.03, sat_p90=110, aspect_min=1.5, aspect_max=4.5,
          h_px_min=30, h_n_max=0.30)


def load():
    rows = []
    for r in csv.DictReader(open(CSV, encoding='utf-8')):
        rows.append(dict(
            source=r['source'], label=r['label'],
            core_frac=float(r['y_core_frac']), sat_p90=float(r['y_sat_p90']),
            aspect=float(r['aspect']), h_px=int(r['h_px']), h_n=float(r['h_n']),
            cx_n=float(r['cx_n']), cy_n=float(r['cy_n']), y1_n=float(r['y1_n']),
        ))
    return rows


def in_hud(cx_n, cy_n, y1_n):
    if cx_n < 0.17 and cy_n < 0.30: return True
    if cx_n > 0.72 and cy_n < 0.30: return True
    if cy_n < 0.08: return True
    if y1_n > 0.80: return True
    return False


def in_gun(cx_n, cy_n, h_n):
    return cy_n > 0.68 and 0.30 < cx_n < 0.70 and h_n > 0.12


def gate(r, th, version):
    """Return True if likely_enemy (passes gate)."""
    reasons = []
    if r['core_frac'] < th['core_frac']: reasons.append('core_frac')
    # --- sat_p90: v1 hard-reject; v2 conditional (culprit #1) ---
    if version == 'v1':
        if r['sat_p90'] < th['sat_p90']: reasons.append('sat_p90')
    else:
        # v2: only reject on sat when the box is ALSO yellow-empty in the core.
        # Bright-skin / muzzle-flash enemies have HIGH sat but the rejection was
        # spurious when core_frac already shows a real silhouette. So keep sat as a
        # reject ONLY for low-core boxes (texture-on-yellow-wall junk), demote to
        # a weak signal otherwise.
        if r['sat_p90'] < th['sat_p90'] and r['core_frac'] < th['sat_core_guard']:
            reasons.append('sat_p90')
    if not (th['aspect_min'] <= r['aspect'] <= th['aspect_max']): reasons.append('aspect')
    if r['h_px'] < th['h_px_min']: reasons.append('h_px')
    # --- h_n: v1 hard <=0.30; v2 raised to allow close full-body (culprit #2) ---
    if r['h_n'] > th['h_n_max']: reasons.append('h_n')
    if in_hud(r['cx_n'], r['cy_n'], r['y1_n']): reasons.append('hud_zone')
    if in_gun(r['cx_n'], r['cy_n'], r['h_n']): reasons.append('gun_zone')
    return not reasons, reasons


def score(rows, th, version):
    tp = fp = fn = tn = 0
    for r in rows:
        passed, _ = gate(r, th, version)
        enemy = r['label'] == 'enemy'
        if passed and enemy: tp += 1
        elif passed and not enemy: fp += 1
        elif not passed and enemy: fn += 1
        else: tn += 1
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    return dict(tp=tp, fp=fp, fn=fn, tn=tn, prec=round(prec, 3), rec=round(rec, 3),
                fn_rate=round(fn / (tp + fn), 3) if tp + fn else 0.0)


def wilson(k, n, z=1.96):
    if n == 0: return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    m = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5)
    return (round((c - m) / d, 3), round((c + m) / d, 3))


def report_split(rows, th, version, label):
    core = [r for r in rows if r['source'] != 'gold_ranked']
    rank = [r for r in rows if r['source'] == 'gold_ranked']
    sc = score(core, th, version); sr = score(rank, th, version); sa = score(rows, th, version)
    print(f'\n--- {label} ({version}) ---')
    for tag, s, rs in [('CORE (dm+gold_dm+t102, no teammate-risk)', sc, core),
                       ('RANKED holdout (gold_ranked, teammate-risk)', sr, rank),
                       ('POOL (all 330)', sa, rows)]:
        pci = wilson(s['tp'], s['tp'] + s['fp']); rci = wilson(s['tp'], s['tp'] + s['fn'])
        print(f'  {tag:52s} prec {s["prec"]:.3f} {pci}  rec {s["rec"]:.3f} {rci}  '
              f'(tp{s["tp"]} fp{s["fp"]} fn{s["fn"]} tn{s["tn"]})')
    return sc


def fn_breakdown(rows, th, version):
    """Which reason drives each FN — to confirm sat_p90/h_n are the culprits."""
    from collections import Counter
    c = Counter()
    for r in rows:
        if r['label'] != 'enemy': continue
        passed, reasons = gate(r, th, version)
        if not passed:
            for rn in reasons: c[rn] += 1
    return c


def main():
    rows = load()
    core = [r for r in rows if r['source'] != 'gold_ranked']

    # ---- v1 reproduce ----
    v1_core = report_split(rows, V1, 'v1', 'v1 REPRODUCED')
    print('  v1 FN reasons (CORE enemies):', dict(fn_breakdown(core, V1, 'v1')))

    # ---- v2 candidate ----
    # Fix 1: sat_p90 demoted to conditional — reject only if core also yellow-empty.
    #   sat_core_guard = core_frac above which we TRUST the silhouette and ignore low sat.
    # Fix 2: h_n_max raised 0.30 -> 0.42 to admit close full-body (dm0703e mechanism).
    V2 = dict(V1)
    V2['sat_core_guard'] = 0.03   # == core_frac floor: if core has any yellow silhouette, keep
    V2['h_n_max'] = 0.42
    report_split(rows, V2, 'v2', 'v2 CANDIDATE')
    print('  v2 FN reasons (CORE enemies):', dict(fn_breakdown(core, V2, 'v2')))

    # self-check: v2 must not lose precision on CORE below 0.85, must not lose recall vs v1
    s2 = score(core, V2, 'v2')
    assert s2['prec'] >= 0.85, f'v2 CORE prec {s2["prec"]} < 0.85 floor'
    assert s2['rec'] >= v1_core['rec'], f'v2 rec {s2["rec"]} < v1 {v1_core["rec"]}'
    print('\nself-check OK: v2 CORE prec >= .85 and rec >= v1')


if __name__ == '__main__':
    main()
