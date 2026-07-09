#!/usr/bin/env python3
r"""FORENSICS 8ms — trả lời MỘT câu: cadence ~8ms trong MouseTester CSV là

  (A) QUANTIZED-TIMER  — đồng-hồ TOOL đóng-dấu event vào lưới ~8ms (BIN),
  (B) REAL-LOW-POLLING — chuột THẬT chỉ poll ~125Hz (mỗi dòng = 1 report thật),
  (C) COALESCED        — event 1kHz thật bị GỘP nhiều-cái-một-dòng dưới 1 dấu-thời-gian,

bằng data-facts trên chính 3 CSV, KHÔNG đoán từ nhãn hộp / driver.

CSV format (MouseTester):
  line0: "MouseTester"
  line1: CPI (vd 3200)
  line2: xCount,yCount,Time (ms),buttonflags
  data : dx, dy, t_ms, flags   (bit0=left_down mask? -> KHÔNG; đây là buttonflags EVENT:
         1=LEFT_DOWN 2=LEFT_UP 4=RIGHT_DOWN 8=RIGHT_UP, 0=move-only)

5 XÉT NGHIỆM (mỗi cái = một cột bằng-chứng, verdict tổng ở cuối):
  1. FRACTIONAL — Time(ms) có phần thập phân không? (0 hết = timer nguyên-ms;
     đa dạng liên-tục = timer mịn / per-event stamp).
  2. DT-HISTOGRAM — dt giữa mọi dòng liên tiếp: đỉnh có ĐÚNG 8.000 sắc không, hay rải?
     min dt dương; và CÓ CỤM nhiều dòng CÙNG timestamp không (dt==0 burst = coalesce).
  3. LATTICE (mấu chốt) — dòng CLICK (flags != 0) có nằm ĐÚNG lưới của dòng-move không?
     Đo residual của t_click so với lưới ước-lượng (t0 + k*period). Click rơi LỆCH lưới
     tự-do = mỗi-dòng-là-event-thật -> POLLING/EVENT. Click DÍNH lưới (residual~0) = timer bin.
     Đối-chứng: residual của chính dòng-move (nếu move cũng dính lưới -> lưới là thật).
  4. MAGNITUDE — |dx|,|dy| mỗi dòng lúc flick: to (~8x kỳ-vọng 1ms của 4000Hz) = gộp-8ms,
     hay cỡ đơn-vị = event đơn. So median|step| ở dòng move nhanh.
  5. VERDICT — tổng-hợp -> QUANTIZED-TIMER / REAL-LOW-POLLING / COALESCED + THUỐC.

KHÔNG dep ngoài stdlib. In tiếng-Việt -> cần PYTHONUTF8=1 trên Windows.
"""
from __future__ import annotations

import argparse
import csv
import math
import statistics
import sys
from collections import Counter
from pathlib import Path

# nút EVENT flags (không phải bitmask trạng-thái)
CLICK_FLAGS = {1, 2, 4, 8}  # LEFT_DOWN, LEFT_UP, RIGHT_DOWN, RIGHT_UP


# ─────────────────────────────────────────────────────────────────────────────
# LOAD
# ─────────────────────────────────────────────────────────────────────────────
def load(path: str):
    """Trả (cpi, samples) với samples = list (t_ms, dx, dy, flags), THEO THỨ-TỰ FILE
    (KHÔNG sort — pháp-y cần đúng thứ-tự ghi để đo dt & burst cùng-timestamp)."""
    with open(path, newline="", encoding="utf-8", errors="replace") as fh:
        lines = fh.read().splitlines()
    cpi = None
    try:
        cpi = float(lines[1])
    except Exception:
        cpi = None
    samples = []
    raw_time_tokens = []  # giữ chuỗi gốc cột Time để xét fractional chính-xác
    rdr = csv.reader(lines[3:])
    for row in rdr:
        if len(row) < 4:
            continue
        try:
            dx = float(row[0]); dy = float(row[1]); t = float(row[2]); fl = int(float(row[3]))
        except ValueError:
            continue
        samples.append((t, dx, dy, fl))
        raw_time_tokens.append(row[2].strip())
    return cpi, samples, raw_time_tokens


# ─────────────────────────────────────────────────────────────────────────────
# XÉT NGHIỆM 1 — FRACTIONAL
# ─────────────────────────────────────────────────────────────────────────────
def test_fractional(samples, raw_tokens):
    n = len(samples)
    frac_parts = []
    n_integer = 0  # frac == 0 chính xác
    for (t, *_), tok in zip(samples, raw_tokens):
        fp = t - math.floor(t)
        frac_parts.append(fp)
        # nguyên-ms nếu token không có '.' HOẶC phần thập phân toàn 0
        if "." not in tok or float("0." + tok.split(".", 1)[1].rstrip("0") or "0") == 0.0:
            # an-toàn hơn: dựa trên giá-trị
            pass
        if abs(fp) < 1e-9:
            n_integer += 1
    # số giá-trị fractional KHÁC nhau (đa-dạng = timer mịn)
    distinct_frac = len(set(round(fp, 4) for fp in frac_parts))
    # phân-bố fractional theo 10 bin [0,1)
    hist = [0] * 10
    for fp in frac_parts:
        b = min(9, int(fp * 10))
        hist[b] += 1
    return {
        "n": n,
        "n_integer_ms": n_integer,
        "pct_integer": 100.0 * n_integer / n if n else 0.0,
        "distinct_frac_vals": distinct_frac,
        "frac_hist_deciles": hist,
    }


# ─────────────────────────────────────────────────────────────────────────────
# XÉT NGHIỆM 2 — DT HISTOGRAM + BURST cùng-timestamp
# ─────────────────────────────────────────────────────────────────────────────
def test_dt(samples):
    ts = [s[0] for s in samples]
    dts = [ts[i + 1] - ts[i] for i in range(len(ts) - 1)]
    if not dts:
        return {}
    pos_dts = [d for d in dts if d > 1e-9]
    n_zero = sum(1 for d in dts if abs(d) < 1e-9)      # cùng timestamp EXACT (burst/coalesce)
    n_neg = sum(1 for d in dts if d < -1e-9)           # thời-gian giật lùi (bất-thường)
    min_pos = min(pos_dts) if pos_dts else None
    med = statistics.median(dts)
    # histogram gom 0.5ms bin từ 0..20ms
    binw = 0.5
    hist = Counter()
    for d in dts:
        if 0 <= d <= 20.0:
            hist[round(d / binw) * binw] += 1
    top = sorted(hist.items(), key=lambda kv: -kv[1])[:12]
    # "đỉnh có sắc ĐÚNG 8.000?" -> đo mức tập-trung quanh mode-of-moving
    # lấy các dt trong [5,12] (vùng "một report") rồi xem std
    band = [d for d in dts if 5.0 <= d <= 12.0]
    band_std = statistics.pstdev(band) if len(band) > 1 else None
    band_mean = statistics.mean(band) if band else None
    # bao nhiêu % dt rơi ĐÚNG 8.000±0.05 (sắc lưới) vs trong dải 7-9 (rải)
    n_sharp8 = sum(1 for d in dts if abs(d - 8.0) < 0.05)
    n_band79 = sum(1 for d in dts if 7.0 <= d <= 9.0)
    return {
        "n_dt": len(dts),
        "n_zero_dt": n_zero,
        "pct_zero_dt": 100.0 * n_zero / len(dts),
        "n_neg_dt": n_neg,
        "min_pos_dt": min_pos,
        "median_dt": med,
        "band_5_12_mean": band_mean,
        "band_5_12_std": band_std,
        "n_sharp_8_000": n_sharp8,
        "pct_sharp_8_000": 100.0 * n_sharp8 / len(dts),
        "n_band_7_9": n_band79,
        "hist_top12_0p5ms": top,
    }


# ─────────────────────────────────────────────────────────────────────────────
# XÉT NGHIỆM 3 — LATTICE TEST (mấu chốt)
# ─────────────────────────────────────────────────────────────────────────────
def _estimate_period(ts):
    """Ước-lượng chu-kỳ lưới từ các dt 'một report' (mode vùng 5-12ms)."""
    dts = [ts[i + 1] - ts[i] for i in range(len(ts) - 1)]
    band = [d for d in dts if 5.0 <= d <= 12.0]
    if not band:
        band = [d for d in dts if d > 0]
    return statistics.median(band) if band else None


def test_lattice(samples):
    """So residual-so-với-lưới của dòng CLICK vs dòng MOVE.

    Lưới ước-lượng: dùng regression các dòng MOVE (event trong-máy có thể đều),
    period = median dt-move. Với mỗi dòng, residual = phần-dư của (t - t0) so với period,
    gập về [-period/2, period/2]. Nếu MOVE residual ~0 (lưới thật) và CLICK residual
    cũng ~0 -> click DÍNH lưới = timer-bin. Nếu CLICK residual RẢI (RMS lớn ~ period/4..period/2)
    trong khi move dính -> click là event THẬT lệch lưới = có nguồn-event ngoài lưới -> polling/coalesce.
    Nếu CẢ move lẫn click đều RẢI -> không có lưới cứng -> per-event thật.
    """
    ts = [s[0] for s in samples]
    period = _estimate_period(ts)
    if not period or period <= 0:
        return {"period": period, "note": "no period"}

    move_idx = [i for i, s in enumerate(samples) if s[3] == 0]
    click_idx = [i for i, s in enumerate(samples) if s[3] in CLICK_FLAGS]
    if len(move_idx) < 10:
        return {"period": period, "note": "too few moves"}

    # phase-anchor t0 = t của move đầu; residual gập quanh 0
    t0 = samples[move_idx[0]][0]

    def resid(t):
        r = (t - t0) % period
        if r > period / 2:
            r -= period
        return r

    def rms(idxs):
        rs = [resid(samples[i][0]) for i in idxs]
        return math.sqrt(sum(r * r for r in rs) / len(rs)) if rs else None, rs

    move_rms, move_rs = rms(move_idx)
    click_rms, click_rs = rms(click_idx) if click_idx else (None, [])

    # chuẩn-hoá theo period: 0 = dính lưới hoàn-hảo; ~0.29 = RẢI đều (RMS của phân-bố đều [-p/2,p/2] = p/sqrt(12)=0.289p)
    uniform_rms_norm = 1.0 / math.sqrt(12)  # ~0.2887
    move_rms_norm = move_rms / period if move_rms is not None else None
    click_rms_norm = click_rms / period if click_rms is not None else None

    # phân-loại click theo residual
    n_click = len(click_idx)
    n_click_on_grid = sum(1 for r in click_rs if abs(r) < 0.15 * period) if click_rs else 0
    return {
        "period": period,
        "n_move": len(move_idx),
        "n_click": n_click,
        "move_rms_resid": move_rms,
        "move_rms_norm": move_rms_norm,           # ~0 dính lưới ; ~0.289 rải đều
        "click_rms_resid": click_rms,
        "click_rms_norm": click_rms_norm,
        "uniform_rms_norm_ref": uniform_rms_norm,
        "n_click_on_grid_15pct": n_click_on_grid,
        "pct_click_on_grid": 100.0 * n_click_on_grid / n_click if n_click else None,
        "click_resid_sample": [round(r, 4) for r in click_rs[:20]],
    }


# ─────────────────────────────────────────────────────────────────────────────
# XÉT NGHIỆM 4 — MAGNITUDE lúc flick
# ─────────────────────────────────────────────────────────────────────────────
def test_magnitude(samples, cpi):
    """|step| mỗi dòng lúc di-nhanh. Nếu mỗi dòng gộp 8ms của 4000Hz thì |step|
    sẽ TO (nhiều count/report). Nếu event đơn thì nhỏ. So với 'counts kỳ vọng 1 report'.
    Ta không có ground-truth vận-tốc, nên report phân-bố |step| ở các dòng TỐC CAO (top 5% |step|)."""
    steps = [math.hypot(s[1], s[2]) for s in samples]
    nonzero = [s for s in steps if s > 0]
    if not nonzero:
        return {}
    nonzero.sort()
    n = len(nonzero)

    def pct(p):
        return nonzero[min(n - 1, int(p * n))]

    # dòng move lớn nhất (flick) — top 1%
    top1 = nonzero[int(0.99 * n):]
    return {
        "n_nonzero_steps": n,
        "median_step_counts": statistics.median(nonzero),
        "p90_step_counts": pct(0.90),
        "p99_step_counts": pct(0.99),
        "max_step_counts": nonzero[-1],
        "mean_top1pct_step": statistics.mean(top1) if top1 else None,
        # nếu 4000Hz thật gộp vào 8ms => 1 report ~ 8 sub-events; nhưng counts/report
        # phụ-thuộc tốc-tay, chỉ dùng làm dấu-hiệu tương-đối (ghi rõ trong verdict).
    }


# ─────────────────────────────────────────────────────────────────────────────
# VERDICT
# ─────────────────────────────────────────────────────────────────────────────
def verdict(frac, dt, lat, mag):
    """Suy verdict từ 4 cột bằng-chứng. Trả (label, reasons[])."""
    reasons = []

    frac_is_smooth = frac["pct_integer"] < 5.0 and frac["distinct_frac_vals"] > 100
    if frac_is_smooth:
        reasons.append(
            f"FRACTIONAL: {frac['pct_integer']:.1f}% dòng nguyên-ms, "
            f"{frac['distinct_frac_vals']} giá-trị fractional KHÁC nhau -> timestamp MỊN (per-event stamp), "
            f"KHÔNG phải nguyên-ms."
        )
    else:
        reasons.append(
            f"FRACTIONAL: {frac['pct_integer']:.1f}% dòng nguyên-ms "
            f"({frac['distinct_frac_vals']} frac vals) -> nghiêng timer nguyên/thô."
        )

    # dt sắc 8.000?
    sharp = dt.get("pct_sharp_8_000", 0.0)
    band_std = dt.get("band_5_12_std")
    dt_is_grid = sharp > 30.0  # >30% dt đúng 8.000±0.05 = lưới cứng
    if dt_is_grid:
        reasons.append(
            f"DT: {sharp:.1f}% dt ĐÚNG 8.000±0.05 (lưới sắc) -> BIN 8ms cứng."
        )
    else:
        reasons.append(
            f"DT: chỉ {sharp:.1f}% dt đúng 8.000 sắc; std dải 5-12ms = "
            f"{band_std:.3f}ms -> dt RẢI liên-tục, KHÔNG lưới-cứng-8."
        )

    # burst cùng timestamp?
    pct_zero = dt.get("pct_zero_dt", 0.0)
    coalesced = pct_zero > 1.0
    if coalesced:
        reasons.append(
            f"BURST: {pct_zero:.2f}% cặp dòng CÙNG timestamp exact (dt=0) -> có COALESCE "
            f"(nhiều event 1 dấu-giờ)."
        )
    else:
        reasons.append(
            f"BURST: {pct_zero:.2f}% cặp dt=0 -> gần như KHÔNG dòng nào chung timestamp "
            f"-> mỗi dòng dấu-giờ RIÊNG (không coalesce)."
        )

    # lattice
    click_norm = lat.get("click_rms_norm")
    move_norm = lat.get("move_rms_norm")
    lattice_free = False
    if click_norm is not None:
        # rải đều ~0.289 ; dính lưới ~<0.10
        if click_norm > 0.18:
            lattice_free = True
            reasons.append(
                f"LATTICE: click RMS-residual/period = {click_norm:.3f} "
                f"(rải-đều-lý-thuyết {lat['uniform_rms_norm_ref']:.3f}) -> click LỆCH lưới tự-do "
                f"= mỗi dòng là EVENT THẬT lệch lưới move. move-norm={move_norm:.3f}."
            )
        else:
            reasons.append(
                f"LATTICE: click RMS-residual/period = {click_norm:.3f} (nhỏ) -> click DÍNH lưới "
                f"-> timestamp bị BIN vào lưới. move-norm={move_norm:.3f}."
            )

    # tổng-hợp — ưu-tiên theo sức-chẩn của TỪNG dấu-hiệu:
    #   COALESCED       : nhiều dt=0 burst (dấu-hiệu MẠNH NHẤT, xét TRƯỚC — coalesce làm
    #                     frac ít-đa-dạng đi nên KHÔNG được gate vào frac-mịn)
    #   QUANTIZED-TIMER : dt sắc-8 / click dính lưới / frac nguyên nhiều
    #   REAL-LOW-POLLING: frac mịn + dt rải + click lệch lưới + KHÔNG coalesce + KHÔNG bin
    label = None
    if coalesced:
        smooth_note = "kèm timestamp mịn" if frac_is_smooth else "timestamp lưới/thô"
        label = f"COALESCED (event nhanh gộp dưới 1 timestamp) — {smooth_note}"
    elif dt_is_grid and not frac_is_smooth:
        label = "QUANTIZED-TIMER (đồng-hồ tool đóng-dấu vào lưới ~8ms)"
    elif frac_is_smooth and (lattice_free or not dt_is_grid):
        label = "REAL-LOW-POLLING (~125Hz THẬT — mỗi dòng = một report chuột thật)"
    else:
        label = "KHÔNG-DỨT-KHOÁT (xem các cột — dấu-hiệu trộn)"

    return label, reasons


# ─────────────────────────────────────────────────────────────────────────────
# REPORT
# ─────────────────────────────────────────────────────────────────────────────
def analyze_file(path):
    cpi, samples, raw = load(path)
    frac = test_fractional(samples, raw)
    dt = test_dt(samples)
    lat = test_lattice(samples)
    mag = test_magnitude(samples, cpi)
    label, reasons = verdict(frac, dt, lat, mag)
    return {
        "path": path,
        "cpi": cpi,
        "n_samples": len(samples),
        "frac": frac,
        "dt": dt,
        "lat": lat,
        "mag": mag,
        "label": label,
        "reasons": reasons,
    }


def fmt_file_md(r):
    L = []
    name = Path(r["path"]).name
    L.append(f"### {name}")
    L.append("")
    L.append(f"- CPI: `{r['cpi']}` · mẫu: `{r['n_samples']}`")
    L.append(f"- **VERDICT file này: `{r['label']}`**")
    L.append("")
    f = r["frac"]
    L.append("**XN1 FRACTIONAL**")
    L.append("")
    L.append("| n | nguyên-ms | %nguyên | #frac-distinct |")
    L.append("|---|---|---|---|")
    L.append(f"| {f['n']} | {f['n_integer_ms']} | {f['pct_integer']:.2f}% | {f['distinct_frac_vals']} |")
    L.append("")
    L.append(f"frac-hist deciles [0..1): `{f['frac_hist_deciles']}`")
    L.append("")
    d = r["dt"]
    L.append("**XN2 DT + BURST**")
    L.append("")
    L.append("| median dt | min>0 | %dt=0 (burst) | dt<0 | %dt==8.000±.05 | std(5-12ms) |")
    L.append("|---|---|---|---|---|---|")
    mp = f"{d['min_pos_dt']:.4f}" if d.get("min_pos_dt") is not None else "—"
    bs = f"{d['band_5_12_std']:.4f}" if d.get("band_5_12_std") is not None else "—"
    L.append(
        f"| {d['median_dt']:.4f} | {mp} | {d['pct_zero_dt']:.3f}% | {d['n_neg_dt']} | "
        f"{d['pct_sharp_8_000']:.2f}% | {bs} |"
    )
    L.append("")
    L.append("top-12 dt bin (0.5ms), (dt→count):")
    L.append("")
    L.append("`" + ", ".join(f"{k:g}→{v}" for k, v in d["hist_top12_0p5ms"]) + "`")
    L.append("")
    la = r["lat"]
    L.append("**XN3 LATTICE (mấu chốt)**")
    L.append("")
    if la.get("period"):
        L.append(
            f"| period≈ | #move | #click | move RMS/period | click RMS/period | rải-đều-ref | %click on-grid(15%) |"
        )
        L.append("|---|---|---|---|---|---|---|")
        mn = f"{la['move_rms_norm']:.3f}" if la.get("move_rms_norm") is not None else "—"
        cn = f"{la['click_rms_norm']:.3f}" if la.get("click_rms_norm") is not None else "—"
        pc = f"{la['pct_click_on_grid']:.1f}%" if la.get("pct_click_on_grid") is not None else "—"
        L.append(
            f"| {la['period']:.4f} | {la['n_move']} | {la['n_click']} | {mn} | {cn} | "
            f"{la['uniform_rms_norm_ref']:.3f} | {pc} |"
        )
        L.append("")
        L.append(f"click residual mẫu (ms, vs lưới): `{la.get('click_resid_sample')}`")
    else:
        L.append(f"(không đủ dữ-liệu lưới: {la.get('note')})")
    L.append("")
    m = r["mag"]
    L.append("**XN4 MAGNITUDE step (counts/dòng)**")
    L.append("")
    if m:
        L.append("| median | p90 | p99 | max | mean(top1%) |")
        L.append("|---|---|---|---|---|")
        L.append(
            f"| {m['median_step_counts']:.1f} | {m['p90_step_counts']:.1f} | "
            f"{m['p99_step_counts']:.1f} | {m['max_step_counts']:.1f} | "
            f"{m['mean_top1pct_step']:.1f} |"
        )
    L.append("")
    L.append("**Đọc từng cột (file này):**")
    for rs in r["reasons"]:
        L.append(f"- {rs}")
    L.append("")
    return "\n".join(L)


def build_report(results):
    L = []
    L.append("# PHÁP-Y 8ms — đồng-hồ-tool BIN hay polling THẬT ~125Hz?")
    L.append("")
    L.append("_Sinh bởi `D:/AIM/tools/forensics_8ms.py` — data-facts trên 3 CSV MouseTester, "
             "KHÔNG đoán từ nhãn hộp/driver._")
    L.append("")
    L.append("## Verdict tổng")
    L.append("")
    L.append("| file | mẫu | median dt | %dt=0 | %dt==8.000 | click RMS/period | verdict |")
    L.append("|---|---|---|---|---|---|---|")
    for r in results:
        d = r["dt"]; la = r["lat"]
        cn = f"{la['click_rms_norm']:.3f}" if la.get("click_rms_norm") is not None else "—"
        L.append(
            f"| {Path(r['path']).name} | {r['n_samples']} | {d['median_dt']:.3f} | "
            f"{d['pct_zero_dt']:.2f}% | {d['pct_sharp_8_000']:.1f}% | {cn} | **{r['label']}** |"
        )
    L.append("")
    # verdict hội-tụ?
    labels = set(r["label"].split(" (")[0] for r in results)
    L.append("### Hội-tụ 3 file")
    L.append("")
    if len(labels) == 1:
        L.append(f"Cả 3 file CÙNG verdict họ: **{list(labels)[0]}** -> kết-luận VỮNG (không phải one-tape).")
    else:
        L.append(f"3 file KHÔNG cùng họ verdict: `{labels}` -> đọc từng file, cẩn-trọng.")
    L.append("")
    L.append("---")
    L.append("")
    L.append("## Chi-tiết từng file")
    L.append("")
    for r in results:
        L.append(fmt_file_md(r))
        L.append("---")
        L.append("")
    L.append("## THUỐC (theo verdict)")
    L.append("")
    L.append(
        "- **REAL-LOW-POLLING (~125Hz thật):** chuột/USB đang chạy 125Hz THẬT, không phải bug tool. "
        "Vào phần-mềm chuột (hoặc registry `usbhid`/nút DPI-poll) đặt polling 1000Hz; "
        "hoặc kiểm cổng USB / dây / receiver (2.4G receiver có thể khoá 125/500Hz). "
        "MouseTester chỉ ghi cái nó nhận — sửa NGUỒN, không phải fork tool."
    )
    L.append(
        "- **QUANTIZED-TIMER (tool BIN 8ms):** chuột có thể đã 1kHz nhưng đồng-hồ MouseTester đóng-dấu "
        "thô (dùng `Environment.TickCount`/timer 64Hz ~15.6ms hoặc ~8ms). THUỐC: đổi **fork MouseTester** "
        "dùng `QueryPerformanceCounter`/high-res stamp (amitxv/fork mới), hoặc logger RawInput tự-viết "
        "(WM_INPUT + QPC). Đổi polling chuột KHÔNG cứu được nếu là bin tool."
    )
    L.append(
        "- **COALESCED (event gộp 1 dấu-giờ):** chuột 1kHz thật nhưng tool đọc theo vòng-message thô "
        "(`GetMessage` ~mỗi 8ms) rồi drain cả cụm dưới 1 timestamp. THUỐC: fork/logger dùng "
        "`GetRawInputBuffer` (drain per-event, stamp riêng từng cái) — CẢ HAI (đổi tool + kiểm polling)."
    )
    L.append("")
    L.append("_Ghi-chú chống-bịa: verdict này CHỈ nói cadence-8ms đến từ đâu (timer/poll/coalesce). "
             "KHÔNG nói chuột 'tốt/xấu', KHÔNG suy ra telemetry game. Trần-data giữ nguyên._")
    L.append("")
    return "\n".join(L)


# ─────────────────────────────────────────────────────────────────────────────
# SELFTEST
# ─────────────────────────────────────────────────────────────────────────────
def selftest():
    """3 kịch-bản tổng-hợp -> tool phải phân đúng họ verdict."""
    import io
    ok = True

    def synth_csv(rows, cpi=3200):
        buf = io.StringIO()
        buf.write("MouseTester\n%d\nxCount,yCount,Time (ms),buttonflags\n" % cpi)
        for dx, dy, t, fl in rows:
            buf.write("%d,%d,%s,%d\n" % (dx, dy, repr(t), fl))
        return buf.getvalue()

    import tempfile, os

    def run_rows(rows):
        p = tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8")
        p.write(synth_csv(rows)); p.close()
        r = analyze_file(p.name)
        os.unlink(p.name)
        return r

    # (1) QUANTIZED-TIMER: t đúng lưới 8.000 chằn, frac == 0, click cũng trên lưới
    rows = []
    t = 0.0
    for i in range(400):
        fl = 1 if i == 100 else (2 if i == 103 else 0)
        rows.append((3 if i % 2 else 0, 0 if i % 2 else 2, float(int(t)), fl))  # ép nguyên
        t += 8.0
    r1 = run_rows(rows)
    exp1 = "QUANTIZED-TIMER"
    got1 = r1["label"].split(" (")[0]
    print(f"[selftest] case1 QUANTIZED: got '{got1}'  frac%int={r1['frac']['pct_integer']:.0f} "
          f"sharp8={r1['dt']['pct_sharp_8_000']:.0f}%")
    if got1 != exp1:
        ok = False; print("  FAIL expected", exp1)

    # (2) REAL-LOW-POLLING: dt jitter quanh 8 (7..9 liên-tục), frac mịn, click lệch lưới
    import random
    random.seed(7)
    rows = []; t = 0.0
    click_at = set(range(50, 350, 37))
    for i in range(400):
        step = random.uniform(6.5, 9.5)  # jitter thật, không sắc 8
        t += step
        fl = 1 if i in click_at else 0
        rows.append((random.randint(-40, 40), random.randint(-40, 40), round(t, 4), fl))
    r2 = run_rows(rows)
    exp2 = "REAL-LOW-POLLING"
    got2 = r2["label"].split(" (")[0]
    print(f"[selftest] case2 POLLING: got '{got2}'  frac%int={r2['frac']['pct_integer']:.1f} "
          f"sharp8={r2['dt']['pct_sharp_8_000']:.1f}% clickRMS/period={r2['lat'].get('click_rms_norm')}")
    if got2 != exp2:
        ok = False; print("  FAIL expected", exp2)

    # (3) COALESCED: nhiều dòng CÙNG timestamp (dt=0 burst), frac mịn
    rows = []; t = 0.0
    for i in range(400):
        # mỗi 'report' 8ms có 4 sub-event cùng dấu-giờ
        if i % 4 == 0 and i > 0:
            t += 8.0137
        fl = 1 if i == 120 else 0
        rows.append((random.randint(-20, 20), random.randint(-20, 20), round(t, 4), fl))
    r3 = run_rows(rows)
    exp3 = "COALESCED"
    got3 = r3["label"].split(" (")[0]
    print(f"[selftest] case3 COALESCED: got '{got3}'  %dt0={r3['dt']['pct_zero_dt']:.1f}% "
          f"frac%int={r3['frac']['pct_integer']:.1f}")
    if got3 != exp3:
        ok = False; print("  FAIL expected", exp3)

    print("\n[selftest] %s" % ("PASS 3/3" if ok else "FAIL"))
    return 0 if ok else 1


# ─────────────────────────────────────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────────────────────────────────────
def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Pháp-y cadence 8ms MouseTester: QUANTIZED-TIMER / REAL-LOW-POLLING / COALESCED.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument("csv", nargs="*", help="đường-dẫn CSV MouseTester (nhiều file được)")
    ap.add_argument("--out", help="ghi báo-cáo markdown ra file này")
    ap.add_argument("--selftest", action="store_true", help="chạy self-test tổng-hợp (không cần file ngoài)")
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()

    if not args.csv:
        ap.error("cần ít-nhất 1 CSV (hoặc --selftest)")

    results = []
    for p in args.csv:
        if not Path(p).exists():
            print(f"[skip] không thấy: {p}", file=sys.stderr)
            continue
        results.append(analyze_file(p))

    if not results:
        print("không file nào đọc được", file=sys.stderr)
        return 2

    report = build_report(results)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(report, encoding="utf-8")
        print(f"[ok] wrote {args.out}")
    else:
        print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
