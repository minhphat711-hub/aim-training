#!/usr/bin/env python3
"""transfer_board.py — BẢNG ĐƯỜNG-TRUYỀN lab -> DM -> ranked (ý #5).

Trả lời "lab có truyền vào game không" bằng SỐ: settled-fire CÙNG THƯỚC mouse-native
(pre60_path<250c/60ms) ở cả 3 phòng + hold_p50 + n + độ tươi data.

⚠ BẪY W9 (CLAUDE.md / SACH §3): settled_fire_engine (avro) = 90-100% lab-click — CẤM đặt
cạnh settled-fire mouse. Bảng này CHỈ dùng thước mouse-native (250c/60ms) cả 3 phòng; nhãn
thước in ngay header. LAB ở đây = lab_settled.py (mouse csv), KHÔNG phải avro.

Nguồn (v1 — settled-fire CHƯA vào aim_store, PENDING 2.3, không đụng schema):
  DM     : outputs/dm_run_*/*/fire_consistency.json (+ fireconsist_*.json). Nhiều run/tape ->
           lấy LATEST theo mtime (bug-guard: dm_run_t100=24/108 mới > dm_run_0703_night 15/63;
           chỉ bản mới cho pool ratify 45/253). def_sig đọc từ aim_store (registry chuẩn),
           fallback grep DATA_DM. Pool per def_sig = cộng k/n + Wilson.
  LAB    : tools/lab_settled.py trên "VOD aimlabs/*.csv" (mouse-native cùng thước).
  RANKED : settled-fire chưa parse được k/n -> dòng tĩnh từ CANON §D (stale-flag).

Chạy: & "D:\\AIM\\.venv\\Scripts\\python.exe" tools/transfer_board.py   (PYTHONUTF8=1)
Self-check: --selftest (assert DM pool era-2 = 45/253=17.8%, Siniclick hold~118ms).
"""
import argparse, glob, json, math, os, sqlite3, subprocess, sys, time

ROOT = r"D:\AIM"
STORE = os.path.join(ROOT, "store", "aim_store.sqlite")
LAB_GLOB = r"D:\AIM\VOD aimlabs\*.csv"
PY = sys.executable

# Ranked settled-fire: chưa có k/n parse-được -> tĩnh từ CANON §D (dòng 103).
RANKED_STATIC = {"pct": 15.4, "ci": [11.1, 21.1], "n": "5 trận",
                 "fresh": "07-03 — STALE", "src": "CANON §D"}


def wilson(k, n):  # copy aim_power.py / lab_settled.py
    if n == 0:
        return (0.0, 0.0, 1.0)
    z = 1.959964; p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (p, max(0.0, c - h), min(1.0, c + h))


def store_defsig():
    """tape -> def_sig từ aim_store (registry chuẩn; giải được t100 vốn KHÔNG có DATA file)."""
    m = {}
    if not os.path.isfile(STORE):
        return m
    c = sqlite3.connect(STORE)
    try:
        for tape, ds in c.execute("SELECT DISTINCT tape, def_sig FROM shots"):
            if tape and ds:
                m[tape] = ds.split("�")[0].split("·")[0].strip()  # cắt rác encode t90
    except sqlite3.Error:
        pass
    c.close()
    return m


def grep_defsig(tape):
    """fallback: grep def-sig trong DATA_DM_*_<tape>.md."""
    import re
    for p in glob.glob(os.path.join(ROOT, "outputs", f"DATA_DM_*{tape}*.md")):
        try:
            txt = open(p, encoding="utf-8", errors="ignore").read()
        except OSError:
            continue
        m = re.search(r"dm-vandal-125hz-v1|dm-phantom-125hz-v1|dm-125hz|v3\.4-clean", txt)
        if m:
            return m.group(0)
    return None


def scan_dm():
    """{tape: (k, n, def_sig, mtime, path)} — latest run per tape."""
    ds_store = store_defsig()
    pats = [os.path.join(ROOT, "outputs", "dm_run_*", "*", "fire_consistency.json"),
            os.path.join(ROOT, "outputs", "dm_run_*", "*", "fireconsist_*.json")]
    files = [f for p in pats for f in glob.glob(p)]
    best = {}  # tape -> (mtime, path, k, n)
    for f in files:
        tape = os.path.basename(os.path.dirname(f))  # dm_run_X/<tape>/...
        try:
            d = json.load(open(f, encoding="utf-8"))
            k, n = d["settled_fire"], d["n_flick"]
        except (OSError, KeyError, ValueError):
            continue
        mt = os.path.getmtime(f)
        if tape not in best or mt > best[tape][0]:
            best[tape] = (mt, f, k, n)
    out = {}
    for tape, (mt, f, k, n) in best.items():
        ds = ds_store.get(tape) or grep_defsig(tape) or "UNKNOWN"
        out[tape] = (k, n, ds, mt, f)
    return out


def scan_lab():
    """chạy lab_settled.py -> list dict per-file (mtime order = thứ tự tập)."""
    tool = os.path.join(ROOT, "tools", "lab_settled.py")
    try:
        r = subprocess.run([PY, tool, "--csv", LAB_GLOB],
                           capture_output=True, text=True, timeout=300)
        return json.loads(r.stdout)["files"]
    except (subprocess.SubprocessError, json.JSONDecodeError, KeyError) as e:
        return {"error": str(e)}


def fmt_ci(lo, hi):
    return f"[{lo:.1f},{hi:.1f}]"


def build(as_json=False):
    dm = scan_dm()
    lab = scan_lab()

    # DM: pool theo def_sig
    pools = {}
    for tape, (k, n, ds, mt, f) in dm.items():
        pools.setdefault(ds, {"k": 0, "n": 0, "tapes": []})
        pools[ds]["k"] += k; pools[ds]["n"] += n
        pools[ds]["tapes"].append(tape)
    for ds, pv in pools.items():
        p, lo, hi = wilson(pv["k"], pv["n"])
        pv["pct"] = round(100 * p, 1); pv["ci"] = [round(100 * lo, 1), round(100 * hi, 1)]

    era2 = pools.get("dm-vandal-125hz-v1")  # DM đo-chính era-2

    # LAB: hold Siniclick + dải settled
    lab_hold_sini = None; lab_settled_lo = lab_settled_hi = None
    lab_ok = isinstance(lab, list) and len(lab) > 0  # rỗng = không thấy csv, coi như thiếu nguồn
    if lab_ok:
        for fr in lab:
            if "siniclick" in fr["file"].lower():
                lab_hold_sini = fr["hold_p50"]
        pcts = [fr["pct"] for fr in lab]
        if pcts:
            lab_settled_lo, lab_settled_hi = min(pcts), max(pcts)

    if as_json:
        return {"dm_pools": pools, "lab": lab, "ranked": RANKED_STATIC}

    L = []
    L.append("═" * 74)
    L.append("BẢNG ĐƯỜNG-TRUYỀN  lab → DM → ranked   (ý #5)")
    L.append("THƯỚC DUY NHẤT: settled-fire MOUSE-NATIVE (pre60_path < 250 counts / 60ms)")
    L.append("⚠ KHÔNG phải settled_engine avro (90-100%) — cấm so (bẫy W9)")
    L.append("═" * 74)
    L.append(f"{'PHÒNG':<10}{'settled-fire':<22}{'hold_p50':<12}{'n':<10}{'độ tươi'}")
    L.append("─" * 74)

    # DM row = pool era-2 Vandal (đo-chính)
    if era2:
        L.append(f"{'DM (era-2':<10}{str(era2['pct'])+'% '+fmt_ci(*era2['ci']):<22}"
                 f"{'~120ms*':<12}{str(era2['k'])+'/'+str(era2['n']):<10}"
                 f"đêm 07-05/06 (đọc-CHIỀU)")
        L.append(f"{' Vandal)':<10}{'':<22}{'':<12}"
                 f"{'':<10}tapes: {', '.join(sorted(era2['tapes']))}")
    else:
        L.append(f"{'DM':<10}n/a — không thấy pool dm-vandal-125hz-v1")

    # LAB row = dải (min-max) + Siniclick làm neo hold
    if lab_ok:
        lab_settled = f"{lab_settled_lo:.1f}–{lab_settled_hi:.1f}%"
        L.append(f"{'LAB':<10}{lab_settled:<22}{str(lab_hold_sini)+'ms†':<12}"
                 f"{str(len(lab))+' task':<10}mới (chạy tại chỗ)")
    else:
        why = lab.get("error") if isinstance(lab, dict) else "không thấy .csv trong VOD aimlabs"
        L.append(f"{'LAB':<10}n/a — {why}")

    # RANKED row = tĩnh CANON
    r = RANKED_STATIC
    L.append(f"{'RANKED':<10}{str(r['pct'])+'% '+fmt_ci(*r['ci']):<22}{'n/a':<12}"
             f"{r['n']:<10}{r['fresh']} ({r['src']})")
    L.append("─" * 74)
    L.append("* DM hold ~120ms = thói-quen-tay nền (hold p50 127ms t103 / lab t88 118ms — CANON dòng 41)")
    L.append("† LAB hold neo = Siniclick Pause 2Click (task nhịp-đôi, đại-diện hold-tap lab)")

    # dòng đọc-chiều tự động
    if era2 and lab_ok:
        L.append("")
        L.append("ĐỌC-CHIỀU (tự-sinh):")
        L.append(f"  lab {lab_settled_lo:.0f}–{lab_settled_hi:.0f}%  vs  DM {era2['pct']:.1f}%  vs  "
                 f"ranked {r['pct']:.1f}%  →")
        L.append(f"  khoảng-cách {lab_settled_hi:.0f}→{era2['pct']:.0f}→{r['pct']:.0f} = ĐIỀU KIỆN, "
                 f"KHÔNG phải kỹ-năng (NL-VĐ5).")
        L.append(f"  Tay settle được ở lab; áp-lực (DM) rồi crossfire 5v5 (ranked) BÓP mất settle.")
    L.append("═" * 74)
    return "\n".join(L)


def selftest():
    dm = scan_dm()
    era2_tapes = {"t100", "t103", "t104", "t106"}
    k = sum(dm[t][0] for t in era2_tapes if t in dm)
    n = sum(dm[t][1] for t in era2_tapes if t in dm)
    assert (k, n) == (45, 253), f"DM era-2 pool {k}/{n} != 45/253 (bug quét — check latest-mtime t100)"
    p = round(100 * k / n, 1)
    assert p == 17.8, f"pct {p} != 17.8"
    # t100 phải là bản 24/108 (latest), không phải 15/63 (night)
    assert dm["t100"][:2] == (24, 108), f"t100 = {dm['t100'][:2]} — không lấy latest run"
    lab = scan_lab()
    sini = [f for f in lab if "siniclick" in f["file"].lower()]
    assert sini and abs(sini[0]["hold_p50"] - 118.1) < 1.0, f"Siniclick hold {sini}"
    print("SELFTEST PASS: DM era-2 45/253=17.8% · t100=24/108 (latest) · Siniclick hold=118.1ms")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
    elif a.json:
        print(json.dumps(build(as_json=True), ensure_ascii=False, indent=1))
    else:
        print(build())
