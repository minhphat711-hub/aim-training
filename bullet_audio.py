#!/usr/bin/env python3
"""bullet_audio — đếm VIÊN THẬT per-click từ audio 48kHz (không nhận bằng tiếng súng).

Nguyên lý: click-log cho biết CỬA bắn (down..up). Trong cửa, dò onset ATTACK-based
(sườn dựng), rồi LƯỢC comb neo vào click-down: viên-1 ∈ [down+5,down+95ms], viên-k tại
+k×cycle±tol. Địch bắn nhịp khác / không khóa pha click → rơi khỏi lược. Chu-kỳ TỰ ĐO
per-burst (median gap khi ≥3 viên) → bắt được buff fire-rate + súng lạ.

Hai bài học từ probe (spec P1-15):
  - onset PHẢI attack-based (fast-MA vượt slow-MA × k + refractory), CẤM threshold-crossing
    trên envelope → tránh (a) lưới onset đều ~59ms, (b) onset TRƯỚC click-down trong cửa yên.
  - hết-băng giữa sấy: audio ngừng dù tay giữ → audio đếm SỰ THẬT (< hold-estimate).
  - click 0-onset = click câm (menu/chết/đổi súng) → flag silent, lọc chéo cho dead-gate.

Env: PYTHONUTF8=1. Video=mouse+offset (giây). CSV = MouseTester (đọc qua read_csv.load).
"""
from __future__ import annotations
import argparse, json, os, subprocess, sys, time
import numpy as np

# read_csv.load() sống ở skills/fight-zones/scripts — dùng chung parser MouseTester
sys.path.insert(0, r"D:\AIM\skills\fight-zones\scripts")
from read_csv import load as load_mouse  # noqa: E402

SR = 48000  # spec: audio 48k

# ── cửa per-click (spec) ──
WIN_PRE = 0.060     # down - 60ms
WIN_POST = 0.180    # up + 180ms
B1_LO, B1_HI = -0.010, 0.110  # viên-1 ∈ [down-10, down+110ms] (jitter sync ±ms + latency)
COMB_TOL = 0.020              # ±20ms quanh +k×cycle (apex đỉnh audio dao-động)
NEXTCLICK_GUARD = 0.010       # đóng cửa 10ms TRƯỚC click kế → không nuốt viên click sau

# bảng cadence súng (ms) cho --cycle-ms auto — sai số ±6ms, ngoài bảng → UNKNOWN
WEAPON_CADENCE = {"Vandal": 102.5, "Phantom": 90.9, "Spectre": 75.0}
WEAPON_TOL = 6.0

# ── onset attack detector (PEAK-PICKING trên fast-energy) ──
# Bài học probe: attack-ratio (fast/slow) CHẾT trong môi-trường-súng vì slow-MA bị nền
# tiếng-súng đội lên → viên-2 rớt. Thay bằng ĐỈNH năng-lượng-nhanh (local maxima = apex
# transient = attack, KHÔNG phải level-crossing → không sinh lưới đều). Sàn = percentile
# TOÀN-TAPE (tuyệt-đối), nên cửa yên-tĩnh → 0 đỉnh (verify quiet 2s/50s = rỗng).
MA_FAST = 0.002     # envelope nhanh 2ms
# refractory 72ms: KHÔNG súng nào bắn nhanh hơn ~13.9/s; cắt ĐỈNH-VANG (reverb tail ~55-65ms
# sau mỗi phát cũng vượt ngưỡng → cụm-gap-giả 50-70ms trong histogram). Verify: refr55 → median
# cadence 70-83ms (nhiễm vang); refr72 → t104 Vandal 100.3ms · t105 Phantom 95.9ms (tách đúng súng).
REFRACTORY = 0.072
FLOOR_PCTILE = 90   # sàn height = p90 fast-energy toàn tape (calib t103: p95 quá gắt, rớt viên)
PROM_FRAC = 0.5     # prominence ≥ 0.5×sàn (đỉnh phải NỔI trên nền, chống răng-cưa nhiễu)


def extract_audio(video):
    """Trích audio MỘT LẦN cả tape → (fast_energy, floor) trong RAM (CẤM ffmpeg per-click).

    Trả fast-energy (MA 2ms của bình-phương biên-độ) + sàn tuyệt-đối (p95 toàn tape) để
    peak-pick per-click chỉ là slice + find_peaks, không tính lại.
    """
    cmd = ["ffmpeg", "-loglevel", "error", "-i", video, "-vn", "-ac", "1", "-ar", str(SR),
           "-af", "highpass=f=1200", "-f", "f32le", "-"]
    raw = subprocess.run(cmd, stdout=subprocess.PIPE).stdout
    x = np.frombuffer(raw, np.float32)
    if len(x) == 0:
        raise SystemExit("ffmpeg trả 0 mẫu audio — sai path video hoặc video không có tiếng?")
    e = x.astype(np.float32) ** 2
    nf = max(1, int(MA_FAST * SR))
    fast = np.convolve(e, np.ones(nf, dtype=np.float32) / nf, mode="same")
    floor = float(np.percentile(fast, FLOOR_PCTILE))
    return fast, floor


def click_windows(mouse):
    """(down_s, up_s) mỗi click trái, đồng hồ MOUSE (giây). up thiếu → +50ms mặc định."""
    _, samples = load_mouse(mouse)  # (t_ms, dx, dy, flags), đã sort theo t
    # buttonflags MouseTester = CỜ SỰ KIỆN (1=down-event, 2=up-event), KHÔNG phải trạng thái.
    # State-machine prev→left cho hold ~0.7ms rác (tái phạm lần 3 — fix 07-06; hold_p50<20ms = parse sai).
    downs, ups = [], []
    for t, _dx, _dy, fl in samples:
        if fl & 1:
            downs.append(t / 1000.0)
        elif fl & 2:
            ups.append(t / 1000.0)
    # ghép up cho từng down (up đầu tiên > down); down cuối chưa up → +50ms
    out = []
    j = 0
    for d in downs:
        while j < len(ups) and ups[j] <= d:
            j += 1
        u = ups[j] if j < len(ups) else d + 0.050
        out.append((d, u))
    return out


def onsets_in(fast_seg, floor):
    """Đỉnh attack trong slice fast-energy → giây tương-đối (từ đầu slice).

    ĐỈNH cục-bộ (find_peaks) ≥ sàn-tuyệt-đối + prominence, cách nhau ≥55ms. Peak-picking
    = apex transient (attack), KHÔNG level-crossing → không sinh lưới; sàn-toàn-tape → cửa
    yên-tĩnh cho 0 đỉnh (không onset-trước-click ma).
    """
    from scipy.signal import find_peaks
    if len(fast_seg) < 2:
        return []
    pk, _ = find_peaks(fast_seg, distance=int(REFRACTORY * SR),
                       height=floor, prominence=floor * PROM_FRAC)
    return [p / SR for p in pk]


def comb_match(onsets, horizon, cycle, hold=None):
    """Lược comb neo click-down (t=0). Trả (n_bullets, cycle_measured, flag_extra, spray_cut).

    onsets: giây tương-đối tính từ down. horizon: mép cuối cửa (giây, so với down) —
    đã cap ở click kế nếu click dày. hold: thời-gian giữ cò (giây) — để chấm spray_cut
    (comb dừng ≥2 chu-kỳ TRƯỚC khi nhả cò = đang giữ mà đạn ngừng → nghi hết-băng/reload).
    """
    if not onsets:
        return 0, None, "silent", False
    o = np.asarray(onsets)
    # viên-1: onset đầu trong [B1_LO, B1_HI]
    cand1 = o[(o >= B1_LO) & (o <= B1_HI)]
    if len(cand1) == 0:
        # có onset nhưng không neo được vào click-down → nhiễu địch/không khóa pha
        return 0, None, "ambiguous", False
    t1 = cand1[0]
    kept = [t1]
    k = 1
    # dừng khi hết onset trong tầm với (horizon = mép cửa)
    while True:
        target = t1 + k * cycle
        if target > horizon + COMB_TOL:
            break
        win = o[(o >= target - COMB_TOL) & (o <= target + COMB_TOL)]
        if len(win):
            # onset gần target nhất
            kept.append(win[np.argmin(np.abs(win - target))])
            k += 1
        else:
            break  # răng gãy → hết băng / ngừng bắn (audio đếm sự thật)
    n = len(kept)
    # chu-kỳ tự-đo: median gap giữa các viên GIỮ (n≥2 → ≥1 gap; gap của burst-2-viên
    # CHÍNH LÀ nhịp súng — pool cấp-tape lấy median mọi gap → ra cadence thật per súng)
    cyc_meas = None
    if n >= 2:
        cyc_meas = float(np.median(np.diff(kept)))
    # nhiễm: nhiều onset lạc ngoài lược so với số viên giữ → contaminated
    extra = len(o) - n
    flag = "clean"
    if extra >= max(2, n):        # onset lạc ≥ số viên (và ≥2) → tiếng địch chen
        flag = "contaminated"
    # spray_cut: comb dừng ≥2 chu-kỳ trước khi nhả cò → đang giữ mà đạn ngừng (hết-băng/reload).
    # last_bullet = mốc viên cuối; hold = lúc nhả cò. Chỉ xét khi CÒN GIỮ (n≥2, hold đủ dài).
    spray_cut = False
    if hold is not None and n >= 2:
        last_bullet = kept[-1]
        if hold - last_bullet >= 2 * cycle:
            spray_cut = True
    return n, cyc_meas, flag, spray_cut


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True)
    ap.add_argument("--mouse", required=True)
    ap.add_argument("--offset", type=float, required=True, help="video_t = mouse_t + offset (giây)")
    ap.add_argument("--cycle-ms", default="102.5",
                    help="nhịp bắn khai (Vandal 102.5, Phantom 90.9) hoặc 'auto' (tự nhận súng từ cadence đo)")
    ap.add_argument("--dead-windows", default=None,
                    help="death_windows.json (schema death_screen) — chia silent-click trong/ngoài cửa chết")
    ap.add_argument("--out", required=True)
    ap.add_argument("--first-shot-lat-ms", default="auto",
                    help="độ trễ down→viên-1 (ms) — 'auto' (dò trong [-10,110]ms) hoặc số (thu cửa b1 quanh ±25ms)")
    args = ap.parse_args()

    t0 = time.time()
    os.makedirs(args.out, exist_ok=True)
    # --cycle-ms auto: neo comb ở default 102.5 (giữ hành-vi v1) rồi nhận súng từ cadence ĐO
    # (median np.diff onset). ⚠ CALIB-KNOB: cadence audio trên DM bị vang/đạn-địch kéo lệch
    # ~6ms → tách Vandal↔Phantom KHÔNG chắc (xem nghiệm-thu); UNKNOWN khi ngoài ±6ms bảng.
    auto_weapon = args.cycle_ms == "auto"
    cycle_declared_ms = 102.5 if auto_weapon else float(args.cycle_ms)
    cycle = cycle_declared_ms / 1000.0

    dead_wins = []
    if args.dead_windows:
        with open(args.dead_windows, encoding="utf-8") as fh:
            dead_wins = json.load(fh)   # [[start_s, end_s], ...] đồng-hồ VIDEO

    # b1 window: auto = [-10,110]ms; số cho trước → thu quanh giá-trị đó ±25ms
    global B1_LO, B1_HI
    if args.first_shot_lat_ms != "auto":
        lat = float(args.first_shot_lat_ms) / 1000.0
        B1_LO, B1_HI = lat - 0.025, lat + 0.025

    fast, floor = extract_audio(args.video)
    dur = len(fast) / SR
    wins = click_windows(args.mouse)

    rows = []
    bullets_total = 0
    n_tap = n_burst = n_spray = n_clean = n_silent = 0
    cyc_all = []    # cadence per-click (comb-kept) → median = cadence cấp-tape
    for ci, (d_m, u_m) in enumerate(wins):
        d_v = d_m + args.offset   # click-down đồng-hồ VIDEO
        u_v = u_m + args.offset
        if d_v < 0 or d_v > dur:  # click rơi ngoài video (mo.csv dài hơn VOD)
            continue
        lo = max(0.0, d_v - WIN_PRE)
        hi = min(dur, u_v + WIN_POST)
        # đóng cửa TRƯỚC click kế → không nuốt viên của click sau (tap-fire sát nhau)
        if ci + 1 < len(wins):
            next_dv = wins[ci + 1][0] + args.offset
            hi = min(hi, next_dv - NEXTCLICK_GUARD)
        if hi <= lo:
            hi = lo + WIN_PRE  # cửa tối-thiểu khi click dày
        seg = fast[int(lo * SR):int(hi * SR)]
        # đỉnh giây tương-đối từ ĐẦU slice → dịch về gốc click-down (t=0 tại d_v)
        ons_seg = onsets_in(seg, floor)
        ons_rel = [(lo + o) - d_v for o in ons_seg]   # so với click-down
        horizon = hi - d_v   # mép cửa (đã cap ở click kế) so với down
        # VẬT LÝ CÒ (fix 07-06): viên k chỉ nổ khi cò CÒN GIỮ tại mốc k×cycle → lược cắt ở
        # hold+35ms (jitter nhả + bin 8ms), KHÔNG phải mép cửa — không cắt thì đỉnh địch/vang
        # tại ~2×cycle bị nhận nhầm viên-3 (probe 7.04/321.04 hold ~123-131ms ra 3 viên giả).
        fire_horizon = (u_m - d_m) + 0.035
        hold = u_m - d_m
        n, cyc_meas, flag, spray_cut = comb_match(ons_rel, min(horizon, fire_horizon), cycle, hold=hold)
        # in_death cho MỌI click (fix A3 07-06): click CÓ ÂM trong cửa chết = tiếng súng người
        # khác/death-cam gán nhầm tay mình (t105 17%) — KHÔNG drop ở đây, downstream tự lọc.
        in_death = 1 if any(s <= d_v <= e for s, e in dead_wins) else 0
        # silent-click trong/ngoài cửa chết (nguồn dead-gate chéo thứ 3)
        dead_flag = ""
        if n == 0:
            dead_flag = "silent_in_death" if in_death else "silent_live"
        rows.append((d_v, hold * 1000.0, n, cyc_meas, flag, spray_cut, dead_flag, in_death))
        if cyc_meas:
            cyc_all.append(cyc_meas)   # cadence per-click (comb-kept) → pool cấp-tape
        bullets_total += n
        if flag == "clean":
            n_clean += 1
        if flag == "silent" or n == 0:
            n_silent += 1
        if n == 1:
            n_tap += 1
        elif 2 <= n <= 4:
            n_burst += 1
        elif n >= 5:
            n_spray += 1

    # ── ghi bullets.csv ── (cột spray_cut/dead_flag CHỈ thêm khi bật cờ mới → base byte-giống bản cũ)
    extended = auto_weapon or bool(args.dead_windows)
    csv_path = os.path.join(args.out, "bullets.csv")
    with open(csv_path, "w", encoding="utf-8") as fh:
        hdr = "t_down_video,hold_ms,n_bullets_audio,cycle_measured_ms,flag"
        if extended:
            hdr += ",spray_cut,dead_flag"
        if args.dead_windows:
            hdr += ",in_death"   # fix A3: cột MỚI ở CUỐI — downstream đọc theo tên, cột cũ y nguyên
        fh.write(hdr + "\n")
        for d_v, hold, n, cyc, flag, spray_cut, dead_flag, in_death in rows:
            cyc_s = f"{cyc*1000:.1f}" if cyc else ""
            line = f"{d_v:.3f},{hold:.1f},{n},{cyc_s},{flag}"
            if extended:
                line += f",{int(spray_cut)},{dead_flag}"
            if args.dead_windows:
                line += f",{in_death}"
            fh.write(line + "\n")

    # agreement audio vs ước-lượng-hold trên cửa CLEAN: hold_est = 1+floor(hold/cycle).
    # ⚠ chỉ có ý-nghĩa khi hold ĐO ĐƯỢC (spray-hold). MouseTester DM log click 1-sample
    # (hold≈0) → hold_est luôn=1; dùng cho tape SẤY/ranked. Ghi n_hold_windows để đọc-chiều.
    agree = tot = 0
    n_hold = 0
    for d_v, hold, n, cyc, flag, spray_cut, dead_flag, in_death in rows:
        if flag != "clean":
            continue
        if hold > 5.0:               # cửa có hold thật (spray)
            n_hold += 1
        hold_est = 1 + int(hold / cycle_declared_ms) if hold > 0 else (1 if n else 0)
        tot += 1
        if n == hold_est:
            agree += 1

    # đếm spray_cut + silent trong/ngoài cửa chết
    n_spray_cut = sum(1 for r in rows if r[5])
    n_silent_death = sum(1 for r in rows if r[6] == "silent_in_death")
    n_silent_live = sum(1 for r in rows if r[6] == "silent_live")

    # --cycle-ms auto: nhận súng từ cadence ĐO (median cyc_all); ngoài ±6ms bảng → UNKNOWN
    weapon = None
    cyc_med_ms = round(float(np.median(cyc_all)) * 1000, 1) if cyc_all else None
    if auto_weapon:
        if cyc_med_ms is None:
            weapon = "UNKNOWN"
        else:
            best = min(WEAPON_CADENCE, key=lambda w: abs(WEAPON_CADENCE[w] - cyc_med_ms))
            weapon = best if abs(WEAPON_CADENCE[best] - cyc_med_ms) <= WEAPON_TOL else "UNKNOWN"
        print(f"[WEAPON] {weapon}  (cadence đo {cyc_med_ms}ms; bảng Vandal 102.5·Phantom 90.9·Spectre 75.0 ±{WEAPON_TOL:.0f})")

    nclk = len(rows)
    summary = {
        "n_clicks": nclk,
        "bullets_total": bullets_total,
        "pct_tap": round(100 * n_tap / nclk, 1) if nclk else 0.0,
        "pct_burst": round(100 * n_burst / nclk, 1) if nclk else 0.0,
        "pct_spray": round(100 * n_spray / nclk, 1) if nclk else 0.0,
        "clean_pct": round(100 * n_clean / nclk, 1) if nclk else 0.0,
        "silent_clicks": n_silent,
        "cycle_declared_ms": cycle_declared_ms,
        "cycle_measured_median": cyc_med_ms,
        "agree_hold_pct": round(100 * agree / tot, 1) if tot else None,
        "n_hold_windows": n_hold,
    }
    if auto_weapon:
        summary["weapon_auto"] = weapon
    if args.dead_windows:
        summary["silent_in_death"] = n_silent_death
        summary["silent_live"] = n_silent_live
    if n_spray_cut:
        summary["spray_cut_windows"] = n_spray_cut
    with open(os.path.join(args.out, "summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=2)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    # runtime KHÔNG vào summary.json (07-06: số phi-metric làm json bất-định) — chỉ stdout
    print(f"[RUNTIME] {time.time() - t0:.1f}s")


def _selftest():
    cyc = 0.0909
    # 3 viên đều nhịp, cò nhả ngay sau viên cuối → KHÔNG spray_cut
    ons = [0.05, 0.05 + cyc, 0.05 + 2 * cyc]
    n, _, _, sc = comb_match(ons, horizon=0.4, cycle=cyc, hold=0.05 + 2 * cyc + 0.02)
    assert n == 3 and sc is False, (n, sc)
    # giữ cò lâu (0.45s) nhưng đạn ngừng ở viên-3 (~0.23s) → cách >2 chu-kỳ → spray_cut
    n, _, _, sc = comb_match(ons, horizon=0.5, cycle=cyc, hold=0.45)
    assert sc is True, (n, sc)
    # không onset → silent, không spray_cut
    assert comb_match([], 0.4, cyc, hold=0.4) == (0, None, "silent", False)
    print("selftest OK")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        _selftest()
    else:
        main()
