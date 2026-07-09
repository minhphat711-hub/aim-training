#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
coach_replay.py — MẠNG 3 GIÁC QUAN: hợp nhất mắt (yolo) + tai/tay (audio bullets)
+ kill (km/banner/leaderboard) của MỘT tape DM thành một trục thời gian + nhật ký HLV.

JOIN + KỂ. KHÔNG đo lại, KHÔNG đẻ metric mới — mọi số lấy nguyên từ artifact có sẵn.

Đơn vị = ENGAGEMENT. Frame = cụm click (tai/tay) cách nhau ≤ gap(1.5s) — cùng ngưỡng gap
mà duel_classify dùng; duel được ATTACH vào engagement chứ không phải ngược lại (duel neo
theo mouse-time nên sót vài cụm; click-cluster mới bắt được mọi pha video-time).
# ponytail: group theo click-gap thay vì đọc thẳng duel.duels — vì duel neo mouse-time
# và bỏ sót cụm (vd video~7s không có duel). Nếu sau này cần đúng biên duel: --frame duel.

Thời-gian: mọi artifact quy về VIDEO-TIME.
  - yolo.csv: t_video sẵn có.
  - bullets.csv / km / banner / leaderboard: đã là video-time.
  - duel.vt: MOUSE-time → +offset (fz/fight_zones.json sync.offset_s).
"""
import argparse, csv, json, os

def read_json(p):
    with open(p, encoding='utf-8') as f:
        return json.load(f)

def read_csv(p):
    with open(p, encoding='utf-8') as f:
        return list(csv.DictReader(f))

def f(x):
    try: return float(x)
    except (TypeError, ValueError): return None

def fmt_t(t):
    m = int(t // 60); s = t - m*60
    return f"{m:02d}:{s:05.2f}"

# ---------- load ----------
def load(run_dir, audio_dir):
    d = {}
    dj = read_json(os.path.join(run_dir, 'duel_classify.json'))
    off = 0.0
    fz = os.path.join(run_dir, 'fz', 'fight_zones.json')
    if os.path.exists(fz):
        off = read_json(fz).get('sync', {}).get('offset_s', 0.0)
    d['offset'] = off
    # duels → video-time windows [t0-0.4, t1+1.2]
    duels = []
    for x in dj['duels']:
        span = sum(x.get('inter', []))/1000.0
        t0 = x['vt'] + off
        duels.append({'t0': t0, 't1': t0+span, 'win': (t0-0.4, t0+span+1.2),
                      'n': x['n'], 'kill': x.get('kill', False),
                      'xzone': x.get('xzone'), 'pattern': x.get('pattern'),
                      'opener_cps': x.get('opener_cps')})
    d['duels'] = duels
    # yolo shots (mắt)
    d['yolo'] = [{'t': f(x['t_video']), 'flag': x['flag'], 'dx': f(x['dx_px']),
                  'dxh': f(x['dx_head_px']), 'target': x['target']}
                 for x in read_csv(os.path.join(run_dir, 'yolo.csv')) if f(x['t_video']) is not None]
    # bullets (tai/tay)
    d['bullets'] = [{'t': f(x['t_down_video']), 'hold': f(x['hold_ms']),
                     'nb': int(x['n_bullets_audio']) if x['n_bullets_audio'] else 0,
                     'flag': x['flag']}
                    for x in read_csv(audio_dir if audio_dir.lower().endswith('.csv')
                                      else os.path.join(audio_dir, 'bullets.csv'))]  # --audio nhận cả dir lẫn file (bẫy UX bắt lúc nghiệm thu 07-06)
    # kills
    kmp = os.path.join(run_dir, 'km')
    d['km'] = [float(x) for x in open(kmp).read().split()] if os.path.exists(kmp) else []
    # death windows
    dwp = os.path.join(run_dir, 'death', 'death_windows.json')
    d['deaths'] = read_json(dwp) if os.path.exists(dwp) else []
    # banner + leaderboard (optional)
    d['banner'] = []; d['lb_max'] = None
    krp = os.path.join(run_dir, 'kill_reconcile.csv')
    if os.path.exists(krp):
        rows = read_csv(krp)
        ch = 'kênh'; do = 'đọc'
        d['banner'] = [f(x['t']) for x in rows if x.get(ch) == 'banner' and f(x['t']) is not None]
        lb = [int(x[do]) for x in rows if x.get(ch) == 'leaderboard' and x.get(do, '').strip().isdigit()]
        d['lb_max'] = max(lb) if lb else None
    # ftf (optional): placement + still_moving (tay còn bay?) keyed by t_video
    d['ftf'] = []
    ftfp = os.path.join(run_dir, 'ftf.csv')
    if os.path.exists(ftfp):
        for x in read_csv(ftfp):
            tv = f(x.get('t_video'))
            if tv is not None:
                d['ftf'].append({'t': tv, 'placement': x.get('placement'),
                                 'still_moving': x.get('still_moving')})
    return d

# ---------- join into engagements ----------
GAP = 1.5

def build_engagements(d):
    bs = sorted(d['bullets'], key=lambda x: x['t'])
    engs = []; cur = None
    for b in bs:
        if cur is None or b['t'] - cur['bullets'][-1]['t'] > GAP:
            cur = {'bullets': [b]}; engs.append(cur)
        else:
            cur['bullets'].append(b)
    for e in engs:
        t0 = e['bullets'][0]['t']; t1 = e['bullets'][-1]['t']
        e['t0'] = t0; e['t1'] = t1
        win = (t0 - 0.4, t1 + 1.2)
        e['yolo'] = [y for y in d['yolo'] if win[0] <= y['t'] <= win[1]]
        e['km'] = [k for k in d['km'] if win[0] <= k <= win[1]]
        e['banner'] = [b for b in d['banner'] if win[0] <= b <= win[1]]
        e['duel'] = next((du for du in d['duels']
                          if not (du['win'][1] < win[0] or du['win'][0] > win[1])), None)
        e['ftf'] = [x for x in d['ftf'] if win[0] <= x['t'] <= win[1]]
        # chết ≤2s sau khi pha kết thúc
        e['died'] = any(t1 <= dw[0] <= t1 + 2.0 or (dw[0] <= t1 <= dw[1]) for dw in d['deaths'])
    return engs

# ---------- render one engagement line ----------
PLACE = {'head': 'ĐẦU', 'chest': 'thân', 'body': 'thân', 'off': 'off'}

def eng_line(e):
    t = e['t0']
    # mắt: placement từ ftf (opener) trước; dxh từ yolo shot ĐẦU có detection
    okshots = [y for y in e['yolo'] if y['flag'] == 'ok' and y['dxh'] is not None]
    ftf0 = e['ftf'][0] if e['ftf'] else None
    if ftf0 and ftf0['placement']:
        head = PLACE.get(ftf0['placement'], ftf0['placement'])
    elif okshots:
        head = {'head': 'ĐẦU', 'body': 'thân', 'off_target': 'off'}.get(okshots[0]['target'], okshots[0]['target'] or 'off')
    elif e['yolo']:
        head = 'no_det'
    else:
        head = '—'
    if okshots:
        dxtxt = f"dx {okshots[0]['dxh']:.0f}px"
    else:
        dxtxt = "dx —"
    tam = f"tâm {head} ({dxtxt})"
    # tay còn bay? ftf.still_moving (ground-truth per-shot); fallback duel.xzone
    du = e['duel']
    sm = ftf0['still_moving'] if ftf0 else None
    if sm == 'True':
        tay = "tay CÒN BAY"
    elif sm == 'False':
        tay = "tay đỗ"
    elif du and du['xzone'] == 'reflick':
        tay = "tay CÒN BAY"
    elif du and du['xzone'] == 'parked':
        tay = "tay đỗ"
    else:
        tay = "tay —"
    # click→viên
    nclick = len(e['bullets'])
    nb = sum(b['nb'] for b in e['bullets'])
    cb = f"{nclick} click→{nb} viên"
    # verdict kênh
    nsrc = 0
    if e['km']: nsrc += 1
    if e['banner']: nsrc += 1
    if du and du['kill']: nsrc += 1
    if e['km'] or e['banner'] or (du and du['kill']):
        verdict = f"KILL ✓×{nsrc}"
    elif e['died']:
        verdict = "CHẾT"
    else:
        verdict = "thoát"
    # cờ. menu-leak = click KHÔNG ra viên (silent/ambiguous nb=0) — click câm menu leak vào
    flags = []
    fl = [b['flag'] for b in e['bullets']]
    ncam = sum(1 for b in e['bullets'] if b['nb'] == 0)
    if ncam >= 2: flags.append(f"menu-leak({ncam} câm)")
    elif ncam == 1: flags.append("1 câm")
    if 'contaminated' in fl: flags.append("contaminated")
    ftag = (" {" + ", ".join(flags) + "}") if flags else ""
    return f"[{fmt_t(t)}] {tam} · {tay} · {cb} · {verdict}{ftag}"

# ---------- totals ----------
def totals(d, engs):
    L = []
    km_n = len(d['km'])
    ban_n = len(d['banner'])
    lb = d['lb_max']
    # banner ngoài km: banner không nằm gần km nào (±2s)
    ban_extra = sum(1 for b in d['banner'] if not any(abs(b-k) <= 2.0 for k in d['km']))
    L.append(f"KILLS 3-kênh: km {km_n if km_n else '—'} · "
             f"banner {ban_n if ban_n else '—'}"
             + (f" ({ban_extra} ngoài km)" if ban_n else "")
             + f" · leaderboard {lb if lb is not None else '—'}")
    L.append(f"DEATHS: {len(d['deaths']) if d['deaths'] else '—'}")
    # settled% + hold + ISI từ audio summary nếu có
    asum = None
    L.append("SETTLED%: — (không đo lại; xem audio summary.json)")
    holds = [b['hold'] for e in engs for b in e['bullets'] if b['hold'] is not None]
    L.append(f"HOLD median: {sorted(holds)[len(holds)//2]:.0f}ms" if holds else "HOLD: —")
    ts = sorted(b['t'] for e in engs for b in e['bullets'])
    isis = [ts[i+1]-ts[i] for i in range(len(ts)-1) if ts[i+1]-ts[i] <= GAP]
    L.append(f"ISI trong-pha median: {sorted(isis)[len(isis)//2]*1000:.0f}ms" if isis else "ISI: —")
    # 1 câu chiều
    nkill = sum(1 for e in engs if e['km'] or e['banner'] or (e['duel'] and e['duel']['kill']))
    ndie = sum(1 for e in engs if e['died'])
    L.append(f"CHIỀU: {len(engs)} pha · ~{nkill} thắng-pha · {ndie} chết-pha "
             f"(kill-tape {km_n} theo km).")
    return L

# ---------- watch ----------
def watch(d, engs, T, rad=5.0):
    print(f"=== WATCH ±{rad}s quanh {fmt_t(T)} (video-time) ===")
    lo, hi = T-rad, T+rad
    print("-- MẮT (yolo) --")
    ys = [y for y in d['yolo'] if lo <= y['t'] <= hi]
    for y in ys:
        print(f"  [{fmt_t(y['t'])}] {y['flag']} target={y['target']} "
              f"dx={y['dx'] if y['dx'] is not None else '—'} dxh={y['dxh'] if y['dxh'] is not None else '—'}")
    if not ys: print("  —")
    print("-- TAI/TAY (bullets) --")
    bs = [b for b in d['bullets'] if lo <= b['t'] <= hi]
    for b in bs:
        print(f"  [{fmt_t(b['t'])}] hold={b['hold']:.0f}ms nb={b['nb']} {b['flag']}")
    if not bs: print("  —")
    print("-- KILL (km / banner / leaderboard) --")
    kk = [k for k in d['km'] if lo <= k <= hi]
    bn = [b for b in d['banner'] if lo <= b <= hi]
    print(f"  km: {[round(k,2) for k in kk] if kk else '—'}")
    print(f"  banner: {[round(b,2) for b in bn] if bn else '—'}")
    print("  ammo/tranh-chấp: —  (không có nguồn ammo trong artifact)")
    print("-- CHẾT --")
    dd = [dw for dw in d['deaths'] if not (dw[1] < lo or dw[0] > hi)]
    print(f"  death_windows: {dd if dd else '—'}")

# ---------- jsonl ----------
def dump_jsonl(d, engs, path):
    with open(path, 'w', encoding='utf-8') as out:
        for y in d['yolo']:
            out.write(json.dumps({'t': y['t'], 'source': 'yolo',
                'payload': {'flag': y['flag'], 'target': y['target'], 'dx': y['dx'], 'dxh': y['dxh']}}, ensure_ascii=False)+'\n')
        for b in d['bullets']:
            out.write(json.dumps({'t': b['t'], 'source': 'audio',
                'payload': {'hold': b['hold'], 'nb': b['nb'], 'flag': b['flag']}}, ensure_ascii=False)+'\n')
        for k in d['km']:
            out.write(json.dumps({'t': k, 'source': 'km', 'payload': {}}, ensure_ascii=False)+'\n')
        for b in d['banner']:
            out.write(json.dumps({'t': b, 'source': 'banner', 'payload': {}}, ensure_ascii=False)+'\n')
        for dw in d['deaths']:
            out.write(json.dumps({'t': dw[0], 'source': 'death', 'payload': {'end': dw[1]}}, ensure_ascii=False)+'\n')

def _selfcheck():
    # join logic: một engagement giả với 3 kênh đồng thuận → phải hiện KILL ✓×3 + tay CÒN BAY
    e = {'t0': 6.98, 't1': 6.98,
         'bullets': [{'t': 6.98, 'hold': 122.0, 'nb': 2, 'flag': 'contaminated'}],
         'yolo': [{'t': 6.98, 'flag': 'ok', 'dx': 79.8, 'dxh': 31.3, 'target': 'off_target'}],
         'km': [7.04], 'banner': [7.0], 'died': False,
         'duel': {'kill': True, 'xzone': 'reflick'},
         'ftf': [{'t': 6.98, 'placement': 'off', 'still_moving': 'True'}]}
    line = eng_line(e)
    assert 'KILL ✓×3' in line, line
    assert 'dx 31px' in line, line
    assert 'CÒN BAY' in line, line
    assert '1 click→2 viên' in line, line
    # menu-leak: 3 click nb=0 → phải flag câm
    e2 = dict(e, bullets=[{'t': 1, 'hold': 90, 'nb': 0, 'flag': 'silent'},
                          {'t': 1.2, 'hold': 90, 'nb': 0, 'flag': 'ambiguous'},
                          {'t': 1.4, 'hold': 90, 'nb': 0, 'flag': 'ambiguous'}],
              km=[], banner=[], duel=None, ftf=[])
    assert 'menu-leak(3 câm)' in eng_line(e2), eng_line(e2)
    print('selfcheck OK')

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--run-dir', required=True)
    ap.add_argument('--audio', required=True)
    ap.add_argument('--report', action='store_true')
    ap.add_argument('--watch', type=float)
    ap.add_argument('--jsonl')
    ap.add_argument('--selfcheck', action='store_true')
    a = ap.parse_args()
    if a.selfcheck:
        _selfcheck(); return
    d = load(a.run_dir, a.audio)
    engs = build_engagements(d)
    if a.watch is not None:
        watch(d, engs, a.watch)
    if a.jsonl:
        dump_jsonl(d, engs, a.jsonl)
        print(f"jsonl → {a.jsonl}  ({len(d['yolo'])+len(d['bullets'])+len(d['km'])+len(d['banner'])+len(d['deaths'])} events)")
    if a.report or (a.watch is None and not a.jsonl):
        print(f"=== NHẬT KÝ HLV — {os.path.basename(a.run_dir.rstrip(os.sep))} "
              f"(offset {d['offset']:.3f}s, {len(engs)} engagement) ===")
        for e in engs:
            print(eng_line(e))
        print("--- TỔNG CUỐI ---")
        for line in totals(d, engs):
            print(line)
    # ponytail: dòng "[runtime]" stderr đã BỎ 07-06 (W-D hygiene) — redirect của nó đẻ rác
    # runtime.txt/t106err.txt ra CWD; cần đo lại thì `Measure-Command` bên ngoài.

if __name__ == '__main__':
    main()
