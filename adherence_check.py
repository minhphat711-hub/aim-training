#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""adherence_check.py — TOA-ĐÃ-KÊ vs BÀI-ĐÃ-TẬP (trạm-A GIA_LAP §5).

Spec nguồn: outputs/GIA_LAP_OPUS_2026-07-05.md §5/§6 (trạm-A) + README_LAB_CURVE.md.
Join lab_curve ⋈ taskData trên playId → mỗi bài-được-kê: lần-tập-gần-nhất + số run
trong cửa-sổ N ngày → cột cảnh-báo STALE ("toa đã kê nhưng chưa tập / tập lâu rồi").

VÌ SAO cần join: lab_curve.csv KHÔNG có tên-bài (chỉ scenario=click/track); taskData.json
map playId→taskName. Khoá join = lab_curve.file ('<playId>.avro') ↔ taskData.playId.

── QUYẾT ĐỊNH THIẾT KẾ (chọn cách RẺ nhất, không sáng tác thêm — luật spec) ──
* NGUỒN TOA (bài-được-kê): spec nói "toa trong BAI_DOC mới nhất hoặc theo spec". Parse prose
  BAI_DOC = không đáng-tin (research project) → default = CANON PAIR mà /tap đã coi là benchmark
  tuần: "VT Microshot" + "VT MiniTS". Override bằng --toa "a,b,c" hoặc --toa-file (1 tên/dòng).
  ponytail: prescription-list, không parser-BAI_DOC. Nâng cấp khi có file toa máy-đọc chuẩn.
* KHỚP TÊN: taskName game bị cắt 8 ký-tự ("VT Micro" cho "VT Microshot"). Khớp = substring
  case-insensitive HAI CHIỀU (toa-token in bai-name HOẶC bai-name in toa-token) → "VT Micro"
  khớp "VT Microshot". ponytail: substring, không fuzzy/levenshtein.
* HAI LOẠI STALE:
  (a) BÀI-STALE  — bài-được-kê không có run nào ≤N ngày (chưa tập / tập quá lâu).
  (b) TOA-STALE  — chính taskData.json cũ (max startedAt > N ngày) → snapshot lỗi-thời,
      "toa đã kê" đang đọc từ nguồn có-thể-đã-đổi. Đây là rủi-ro "im-lặng-sai" GIA_LAP §6.

Zero-dep (stdlib: csv/json/argparse/datetime). PYTHONUTF8-safe (ép utf-8 khi mở file).
Self-test: --selftest (synthetic, không cần data thật).
"""
import argparse
import csv
import json
import sys
from datetime import datetime, timedelta

DEFAULT_LAB = r"D:/AIM/outputs/lab_curve/lab_curve.csv"
DEFAULT_TASKDATA = r"D:/AIM/VOD aimlabs/taskData.json"
# Canon benchmark pair — /tap coi đây là bài chấm tuần (docs/TRAINING_LOG.md §Quy-ước).
DEFAULT_TOA = ["VT Microshot", "VT MiniTS"]


def _parse_iso(s):
    """Parse mtime_iso / startedAt → datetime. Trả None nếu không parse được."""
    if not s:
        return None
    s = s.strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:19], fmt)
        except ValueError:
            continue
    return None


def _bai_name(task_name):
    """CsLevel.<map>.<bai>.<hash> → '<bai>' (field thứ 3). Fallback: nguyên chuỗi."""
    parts = (task_name or "").split(".")
    return parts[2].strip() if len(parts) >= 3 else (task_name or "?")


def load_taskdata(path):
    """playId → bai_name. Bỏ dòng thiếu playId."""
    with open(path, encoding="utf-8") as f:
        rows = json.load(f)
    pid2bai, started = {}, []
    for r in rows:
        pid = r.get("playId")
        if pid:
            pid2bai[pid] = _bai_name(r.get("taskName", ""))
        d = _parse_iso(r.get("startedAt", ""))
        if d:
            started.append(d)
    max_started = max(started) if started else None
    return pid2bai, max_started


def load_practice(lab_path, pid2bai):
    """lab_curve rows → list (bai_name, when:datetime). Join playId; bỏ dòng không map/không ngày."""
    out = []
    with open(lab_path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            stem = (r.get("file", "") or "").rsplit(".", 1)[0]
            bai = pid2bai.get(stem)
            when = _parse_iso(r.get("mtime_iso", ""))
            if bai and when:
                out.append((bai, when))
    return out


def _matches(toa_token, bai_name):
    """Khớp hai-chiều substring case-insensitive."""
    a, b = toa_token.lower().strip(), bai_name.lower().strip()
    return a in b or b in a


def check(toa, practice, days, now):
    """Mỗi bài-được-kê → (last_practiced, n_in_window, stale?). now = mốc 'hôm nay'."""
    cutoff = now - timedelta(days=days)
    report = []
    for token in toa:
        hits = [w for (bai, w) in practice if _matches(token, bai)]
        last = max(hits) if hits else None
        n_recent = sum(1 for w in hits if w >= cutoff)
        stale = last is None or last < cutoff
        report.append({"toa": token, "last": last, "n_recent": n_recent,
                       "n_total": len(hits), "stale": stale})
    return report


def render(report, days, toa_stale_days, now):
    """Bảng text ngắn PYTHONUTF8-safe."""
    L = []
    L.append(f"═ ADHERENCE — toa-đã-kê vs bài-đã-tập ({days} ngày qua, mốc {now:%Y-%m-%d}) ═")
    L.append(f"{'BÀI-KÊ':<18}{'LẦN GẦN NHẤT':<14}{'RUN≤N':>6}{'TỔNG':>6}  CẢNH-BÁO")
    for r in report:
        last = f"{r['last']:%Y-%m-%d}" if r["last"] else "—CHƯA TẬP—"
        age = ""
        if r["last"]:
            d = (now - r["last"]).days
            age = f"({d}d)"
        warn = "⚠ STALE" if r["stale"] else "ok"
        L.append(f"{r['toa']:<18}{last+' '+age:<14}{r['n_recent']:>6}{r['n_total']:>6}  {warn}")
    if toa_stale_days is not None:
        note = (f"⚠ TOA-STALE: taskData.json snapshot cũ {toa_stale_days}d "
                f"(>{days}d) — 'toa' đọc từ nguồn có-thể-đã-đổi, regen taskData trước khi tin."
                if toa_stale_days > days else
                f"taskData.json tươi ({toa_stale_days}d) — snapshot ok.")
        L.append(note)
    n_stale = sum(1 for r in report if r["stale"])
    L.append(f"→ {n_stale}/{len(report)} bài-kê STALE (không tập trong {days} ngày).")
    return "\n".join(L)


def selftest():
    """Synthetic: 1 bài tập gần, 1 bài kê nhưng chưa tập, verify STALE flags."""
    now = datetime(2026, 7, 6)
    pid2bai = {"p1": "VT Micro", "p2": "VT Contr"}  # taskData: 2 bài có tên
    practice = [
        ("VT Micro", now - timedelta(days=2)),   # kê + tập gần → ok
        ("VT Micro", now - timedelta(days=1)),
        ("VT Contr", now - timedelta(days=40)),  # tập nhưng lâu → nếu kê thì stale
    ]
    toa = ["VT Microshot", "VT MiniTS"]  # Microshot khớp "VT Micro"; MiniTS không có
    rep = check(toa, practice, days=7, now=now)
    by = {r["toa"]: r for r in rep}
    assert by["VT Microshot"]["stale"] is False, "Microshot tập 1-2d trước → KHÔNG stale"
    assert by["VT Microshot"]["n_recent"] == 2, "2 run trong 7d"
    assert by["VT MiniTS"]["stale"] is True, "MiniTS chưa tập → STALE"
    assert by["VT MiniTS"]["last"] is None
    # window edge: bài tập đúng 40d, cửa 7d → stale
    rep2 = check(["VT Contr"], practice, days=7, now=now)
    assert rep2[0]["stale"] is True and rep2[0]["n_recent"] == 0
    # window rộng 60d → không stale
    rep3 = check(["VT Contr"], practice, days=60, now=now)
    assert rep3[0]["stale"] is False and rep3[0]["n_recent"] == 1
    # name-match hai chiều + parse
    assert _matches("VT Microshot", "VT Micro") and _matches("VT Micro", "VT Microshot")
    assert not _matches("VT MiniTS", "VT Micro")
    assert _bai_name("CsLevel.Lowgravity56.VT Micro.SBHYKV") == "VT Micro"
    assert _parse_iso("2026-07-06T13:31:57") == datetime(2026, 7, 6, 13, 31, 57)
    assert _parse_iso("2026-06-19 07:59:14") == datetime(2026, 6, 19, 7, 59, 14)
    print("SELFTEST ok (6 assert nhóm PASS)")


def main():
    ap = argparse.ArgumentParser(description="Toa-đã-kê vs bài-đã-tập (adherence).")
    ap.add_argument("--lab", default=DEFAULT_LAB, help="lab_curve.csv")
    ap.add_argument("--taskdata", default=DEFAULT_TASKDATA, help="taskData.json (playId→taskName)")
    ap.add_argument("--days", type=int, default=7, help="cửa-sổ ngày (default 7)")
    ap.add_argument("--toa", default=None, help="tên bài-kê, phẩy-cách (default: VT Microshot,VT MiniTS)")
    ap.add_argument("--toa-file", default=None, help="file 1 tên-bài/dòng (thay --toa)")
    ap.add_argument("--now", default=None, help="mốc 'hôm nay' YYYY-MM-DD (default: bây giờ)")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()

    if args.selftest:
        selftest()
        return

    now = _parse_iso(args.now) if args.now else datetime.now()
    if args.toa_file:
        with open(args.toa_file, encoding="utf-8") as f:
            toa = [ln.strip() for ln in f if ln.strip() and not ln.startswith("#")]
    elif args.toa:
        toa = [t.strip() for t in args.toa.split(",") if t.strip()]
    else:
        toa = list(DEFAULT_TOA)

    pid2bai, max_started = load_taskdata(args.taskdata)
    practice = load_practice(args.lab, pid2bai)
    if not practice:
        print("[WARN] 0 dòng lab_curve join được taskData — kiểm playId/taskData snapshot.",
              file=sys.stderr)
    report = check(toa, practice, args.days, now)
    toa_stale_days = (now - max_started).days if max_started else None
    print(render(report, args.days, toa_stale_days, now))


if __name__ == "__main__":
    main()
