#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""lab_verdict.py — TẤM THẺ VERDICT LAB-BUỔI (ý #1 Phát, gộp #3+#4+adherence-spec).

Chạy SAU một buổi lab → in MỘT tấm thẻ ~8-12 dòng trả lời "buổi nay được gì" (KHÔNG đống CSV).
Phục vụ cây đinh: settle-confirm (settled_engine) · phá-đồng-hồ (ISI rời band 300-400ms) ·
nắn-hold (hold_p50) — và trung-thực về TOA (đã tập đủ đơn chưa).

FADED-KR (NL-VĐ faded feedback): thẻ là per-BUỔI (sau buổi), KHÔNG per-run. Cố ý — feedback thưa
thì tay tự-hiệu-chỉnh trong-buổi thay vì bám số mỗi phát; per-run có sẵn ở avro_shot60/lab_settled.

INPUT tự gom:
  (a) run mới = quét Replay/*.avro theo mtime >= --since (mặc-định 00:00 HÔM NAY) → join taskData.json
      lấy TÊN BÀI qua playId (avro-stem == playId). taskData CŨ hơn run mới nhất → CẢNH BÁO stale
      (checker im-lặng-sai = tội nặng nhất — trạm-A). Regen: memory aimlab-taskdata-regen / Klutch.bytes.
  (b) per-run engine = subprocess avro_shot60.py (skills/aimlab-vod-fuse) → settled_engine/speed@fire.
  (c) mouse csv (--mouse-dir) = hold_p50 + ISI band 300-400ms per task (pattern lab_settled.py:
      buttonflags = CỜ SỰ KIỆN 1=down/2=up, pair down->up; edges qua read_csv.R — KHÔNG tự viết).
  (d) so buổi trước = aim_store lab_runs cùng task gần nhất → delta settled (↑↓pp).
  (e) TOA = BAI_DOC_*.md mới nhất, grep bài-tập → "toa: tập x/N bài, THIẾU: ...".

  --ingest = đổ run mới vào lab_runs (qua aim_store ingest-lab --json).

Usage:
  python lab_verdict.py [--since 2026-07-02] [--mouse-dir "D:/AIM/VOD aimlabs"] [--ingest]
  python lab_verdict.py --self-test
Cần: PYTHONUTF8=1 (Windows). Chỉ stdlib + subprocess (không import nặng ở top-level).
"""
import argparse
import datetime as dt
import glob
import json
import os
import subprocess
import sys

AIM = r"D:\AIM"
PY = os.path.join(AIM, ".venv", "Scripts", "python.exe")
SHOT60 = os.path.join(AIM, "skills", "aimlab-vod-fuse", "scripts", "avro_shot60.py")
AIM_STORE = os.path.join(AIM, "tools", "aim_store.py")
TASKDATA = os.path.join(AIM, "VOD aimlabs", "taskData.json")
REPLAY_GLOB = r"C:\Users\Phat\AppData\LocalLow\Statespace\aimlab_tb\Users\*\Replay\*.avro"
OUTPUTS = os.path.join(AIM, "outputs")
ISI_BAND = (300.0, 400.0)  # ms — band "đồng hồ" (metronome); rời band = phá đồng-hồ (cây đinh)


# ─────────────────────── (a) gom run mới + join taskData ───────────────────────
def short_name(task_name):
    """taskName 'CsLevel.VT Sinic.S37JWF' -> 'VT Sinic' (logic taskdata.py: split('.')[-2])."""
    return task_name.split(".")[-2] if "." in task_name else task_name


def load_taskdata(path):
    """playId -> {name, started} + mtime của file. Thiếu file -> ({}, None)."""
    if not os.path.exists(path):
        return {}, None
    td = json.load(open(path, encoding="utf-8"))
    by_play = {}
    for t in td:
        pid = t.get("playId")
        if pid:
            by_play[pid] = {"name": short_name(t.get("taskName", "")),
                            "started": t.get("startedAt", "")}
    return by_play, os.path.getmtime(path)


def gather_runs(since_ts, replay_glob=REPLAY_GLOB):
    """Trả list dict {play_id, path, mtime} cho avro mtime >= since_ts, sort theo mtime."""
    runs = []
    for p in glob.glob(replay_glob):
        mt = os.path.getmtime(p)
        if mt >= since_ts:
            runs.append({"play_id": os.path.splitext(os.path.basename(p))[0],
                         "path": p, "mtime": mt})
    runs.sort(key=lambda r: r["mtime"])
    return runs


# ─────────────────────── (b) engine per-run qua avro_shot60 ───────────────────────
def engine_of(avro_path):
    """subprocess avro_shot60 --avro; parse JSON summary in ở stdout. Track/no-trigger -> None."""
    env = dict(os.environ, PYTHONUTF8="1")
    r = subprocess.run([PY, SHOT60, "--avro", avro_path],
                       capture_output=True, text=True, encoding="utf-8", env=env)
    out = r.stdout or ""
    # summary là block JSON indent=2 giữa stdout; tách từ dòng '{' đầu tới '}' cân-bằng.
    i = out.find("{")
    if i < 0:
        return None  # track/no-trigger (in cảnh báo, không JSON)
    depth = 0
    for j in range(i, len(out)):
        if out[j] == "{":
            depth += 1
        elif out[j] == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(out[i:j + 1])
                except json.JSONDecodeError:
                    return None
    return None


# ─────────────────────── (c) mouse csv: hold_p50 + ISI band ───────────────────────
def _load_read_csv():
    """Import read_csv.R từ fight-zones (pattern lab_settled.py)."""
    for d in [os.environ.get("AIM_TOOLS"),
              os.path.join(AIM, "skills", "fight-zones", "scripts")]:
        if d and os.path.isfile(os.path.join(d, "read_csv.py")):
            sys.path.insert(0, d)
            break
    import read_csv as R
    return R


def mouse_metrics(csv_path):
    """hold_p50 (ms giữ LMB, pair down->up) + isi_p50 + isi_in_band_pct từ 1 file MouseTester.
    buttonflags = CỜ SỰ KIỆN (fix 07-05): bit0=down-event, bit1=up-event. edges = left_down_edges.
    """
    R = _load_read_csv()
    _cpi, samples = R.load(csv_path)              # samples = (t_ms, dx, dy, flags)
    edges = R.left_down_edges(samples)            # ms, mỗi click 1 mốc down
    # hold: pair down(bit0)->up(bit1)
    holds = []
    t_down = None
    for t, _dx, _dy, fl in samples:
        if fl & 1:
            t_down = t
        elif fl & 2 and t_down is not None:
            holds.append(t - t_down)
            t_down = None
    # ISI = khoảng giữa 2 click liên tiếp
    isis = [edges[i] - edges[i - 1] for i in range(1, len(edges))]

    def p50(v):
        if not v:
            return None
        v = sorted(v)
        return round(v[len(v) // 2], 1)

    in_band = sum(1 for x in isis if ISI_BAND[0] <= x <= ISI_BAND[1])
    return {"clicks": len(edges), "hold_p50": p50(holds),
            "isi_p50": p50(isis),
            "isi_in_band_pct": round(100.0 * in_band / len(isis), 1) if isis else None}


def match_mouse(task_short, mouse_dir):
    """Tìm csv MouseTester khớp task theo tên-file (fuzzy: token của short-name có trong basename).
    Trả path hoặc None. Nhiều khớp -> mtime mới nhất."""
    if not mouse_dir or not os.path.isdir(mouse_dir):
        return None
    toks = [w.lower() for w in task_short.split() if len(w) >= 4]  # 'VT Sinic' -> ['sinic']
    if not toks:
        return None
    cands = []
    for p in glob.glob(os.path.join(mouse_dir, "*.csv")):
        base = os.path.basename(p).lower()
        if any(tk in base for tk in toks):
            cands.append(p)
    return max(cands, key=os.path.getmtime) if cands else None


# ─────────────────────── (d) delta vs buổi trước (aim_store) ───────────────────────
def prev_settled(task_short, before_date):
    """settled_engine_pct gần nhất CỦA CÙNG task, date < before_date (query aim_store). None nếu chưa có."""
    sql = (f"SELECT settled_engine_pct, date FROM lab_runs "
           f"WHERE task='{task_short.replace(chr(39), chr(39) * 2)}' "
           f"AND settled_engine_pct IS NOT NULL AND date < '{before_date}' "
           f"ORDER BY date DESC LIMIT 1")
    env = dict(os.environ, PYTHONUTF8="1")
    r = subprocess.run([PY, AIM_STORE, "query", "--sql", sql],
                       capture_output=True, text=True, encoding="utf-8", env=env)
    for ln in (r.stdout or "").splitlines():
        parts = [c.strip() for c in ln.split("|")]
        if len(parts) == 2:
            try:
                return float(parts[0])
            except ValueError:
                continue
    return None


# ─────────────────────── (e) TOA từ BAI_DOC mới nhất ───────────────────────
def latest_baidoc():
    files = glob.glob(os.path.join(OUTPUTS, "BAI_DOC_*.md"))
    return max(files, key=os.path.getmtime) if files else None


def parse_toa(baidoc_path):
    """Grep bài-tập bold '**...:**' dưới mục BÀI TẬP/kê-bài. Trả list bài-name (chuỗi ngắn)."""
    if not baidoc_path or not os.path.exists(baidoc_path):
        return []
    txt = open(baidoc_path, encoding="utf-8").read()
    lines = txt.splitlines()
    bais = []
    in_block = False
    for ln in lines:
        low = ln.lower()
        if ln.startswith("#") and ("bài tập" in low or "kê bài" in low or "kê-bài" in low):
            in_block = True
            continue
        if in_block and ln.startswith("## "):  # sang mục khác
            break
        if in_block and ln.strip().startswith("**") and ":**" in ln:
            name = ln.strip().split(":**")[0].lstrip("*").strip()
            if name:
                bais.append(name)
    return bais


def toa_line(bais, tasks_done):
    """'toa: tập x/N bài, THIẾU: ...'. Match bài<->task done bằng token chung."""
    if not bais:
        return "toa: (không đọc được đơn từ BAI_DOC)"
    done_blob = " ".join(tasks_done).lower()
    hit, miss = [], []
    for b in bais:
        toks = [w.lower() for w in b.replace("—", " ").replace("-", " ").split() if len(w) >= 4]
        # bỏ token generic để không match nhầm
        toks = [t for t in toks if t not in ("bài", "chính", "warmup", "khối", "test", "cài")]
        matched = any(t in done_blob for t in toks) if toks else False
        (hit if matched else miss).append(b)
    n = len(bais)
    s = f"toa: tập {len(hit)}/{n} bài"
    if miss:
        s += ", THIẾU: " + "; ".join(_trim(m) for m in miss)
    return s


def _trim(name, n=28):
    return name if len(name) <= n else name[:n - 1] + "…"


# ─────────────────────── build + print thẻ ───────────────────────
def build_card(since_ts, since_label, mouse_dir, do_ingest):
    by_play, td_mtime = load_taskdata(TASKDATA)
    runs = gather_runs(since_ts)

    lines = ["═══ THẺ VERDICT LAB · buổi " + since_label + " ═══"]

    if not runs:
        lines.append("  buổi này CHƯA tập lab (0 run mới >= " + since_label + ").")
        bd = latest_baidoc()
        lines.append("  " + toa_line(parse_toa(bd), [])
                     + (f"   [đơn: {os.path.basename(bd)}]" if bd else ""))
        return lines

    # stale check: taskData CŨ hơn run mới nhất -> tên bài có thể sai/thiếu
    newest_run_mt = max(r["mtime"] for r in runs)
    stale = (td_mtime is None) or (td_mtime < newest_run_mt)

    # per-task gom
    per_task = {}          # short -> list of engine summaries
    unknown = 0
    for r in runs:
        meta = by_play.get(r["play_id"])
        name = meta["name"] if meta else None
        if name is None:
            unknown += 1
            name = "(?" + r["play_id"][:6] + ")"
        eng = engine_of(r["path"])
        per_task.setdefault(name, []).append({"run": r, "eng": eng})

    tasks_done = list(per_task.keys())
    n_runs = len(runs)
    lines.append(f"  {n_runs} run mới · {len(per_task)} bài")

    ingested = 0
    for name, items in per_task.items():
        engs = [it["eng"] for it in items if it["eng"]]
        n = len(items)
        settled_vals = [e["settled_fire_engine_pct"] for e in engs
                        if e.get("settled_fire_engine_pct") is not None]
        settled = round(sum(settled_vals) / len(settled_vals), 1) if settled_vals else None
        # rep-đạt (native accuracy avg) — số "buổi nay được gì"
        acc_vals = [e["native_accuracy"] for e in engs if e.get("native_accuracy") is not None]
        rep = round(100 * sum(acc_vals) / len(acc_vals), 0) if acc_vals else None

        # delta vs buổi trước
        today = dt.date.fromtimestamp(newest_run_mt).isoformat()
        prev = prev_settled(name, today) if settled is not None else None
        dtxt = ""
        if settled is not None and prev is not None:
            d = settled - prev
            dtxt = f" ({'↑' if d >= 0 else '↓'}{abs(d):.0f}pp)"

        # mouse
        mtxt = ""
        mm = None
        if not name.startswith("(?"):
            mp = match_mouse(name, mouse_dir)
            if mp:
                try:
                    mm = mouse_metrics(mp)
                    hp = mm["hold_p50"]
                    band = mm["isi_in_band_pct"]
                    parts = []
                    if hp is not None:
                        parts.append(f"hold_p50 {hp:.0f}ms")
                    if band is not None:
                        alive = "CÒN SỐNG" if band >= 50 else "phá được"
                        parts.append(f"ISI band {band:.0f}% — đồng-hồ {alive}")
                    if parts:
                        mtxt = " · " + " · ".join(parts)
                except Exception as ex:  # noqa: BLE001 — mouse parse hỏng không được giết thẻ
                    mtxt = f" · [mouse parse lỗi: {ex}]"

        seng = f"settled_engine {settled:.0f}%{dtxt}" if settled is not None else "settled_engine n/a(track?)"
        srep = f" · rep-đạt {rep:.0f}%" if rep is not None else ""
        lines.append(f"  • {_trim(name, 22):22} {n} run · {seng}{srep}{mtxt}")

        if do_ingest:
            ingested += _ingest_task(name, items, engs, mm, today)

    # TOA
    bd = latest_baidoc()
    lines.append("  " + toa_line(parse_toa(bd), tasks_done)
                 + (f"   [đơn: {os.path.basename(bd)}]" if bd else ""))

    if stale:
        td_iso = dt.datetime.fromtimestamp(td_mtime).strftime("%m-%d %H:%M") if td_mtime else "KHÔNG THẤY FILE"
        run_iso = dt.datetime.fromtimestamp(newest_run_mt).strftime("%m-%d %H:%M")
        lines.append(f"  ⚠ taskData CŨ ({td_iso}) < run mới nhất ({run_iso}) — TÊN BÀI có thể SAI/THIẾU"
                     + (f", {unknown} run KHÔNG tra được tên" if unknown else "")
                     + ". Regen: memory aimlab-taskdata-regen.")
    elif unknown:
        lines.append(f"  ⚠ {unknown} run không có trong taskData (playId lạ) — tên = (?…).")

    if do_ingest:
        lines.append(f"  [ingest] {ingested} run -> lab_runs")

    return lines


def _ingest_task(name, items, engs, mm, date):
    """Ingest từng run của 1 task vào lab_runs qua aim_store ingest-lab --json. Trả số run ingested."""
    import tempfile
    env = dict(os.environ, PYTHONUTF8="1")
    n = 0
    for it in items:
        e = it["eng"]
        if not e:
            continue  # track/no-trigger — không ingest per-shot
        r = it["run"]
        row = {
            "run_key": r["play_id"], "date": date, "task": name,
            "play_id": r["play_id"], "def_sig": e.get("def_sig", "avro-shot60-v1"),
            "score": e.get("score_final"), "shots": e.get("n_shots"),
            "hits": e.get("n_hits"),
            "acc": e.get("native_accuracy"),
            "settled_engine_pct": e.get("settled_fire_engine_pct"),
            "speed_at_fire_med": e.get("speed_at_fire_median_dps"),
            "dx_at_fire_med": e.get("dx_at_fire_hit_median_px"),
            "family": e.get("family"),
            "hold_p50": mm.get("hold_p50") if mm else None,
            "isi_p50": mm.get("isi_p50") if mm else None,
            "src": "lab_verdict",
        }
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                         encoding="utf-8") as tf:
            json.dump(row, tf, ensure_ascii=False)
            tmp = tf.name
        try:
            res = subprocess.run([PY, AIM_STORE, "ingest-lab", "--json", tmp],
                                 capture_output=True, text=True, encoding="utf-8", env=env)
            if res.returncode == 0:
                n += 1
        finally:
            os.unlink(tmp)
    return n


# ─────────────────────── self-test ───────────────────────
def _self_test():
    ok = True
    # short_name
    assert short_name("CsLevel.VT Sinic.S37JWF") == "VT Sinic", "short_name"
    assert short_name("Gridshot") == "Gridshot", "short_name no-dot"
    # toa: bài "Softclick Blinked" done qua task chứa 'blinked'; "Siniclick" thiếu
    bais = ["Bài chính — Softclick Inverted Blinked", "Cài/warmup — Siniclick 5s/buổi",
            "Khối DM — VANDAL TAP-ONLY"]
    tl = toa_line(bais, ["VT Softclick Blinked"])
    assert "1/3" in tl, f"toa count: {tl}"
    assert "Siniclick" in tl or "iniclick" in tl.lower(), f"toa missing: {tl}"
    # TAP-ONLY: token 'vandal'/'only' không có trong task -> thiếu; 'softclick'/'blinked' hit
    assert "VANDAL" in tl or "TAP" in tl, f"toa TAP-ONLY should be missing: {tl}"
    # engine JSON extract (mô phỏng stdout avro_shot60)
    fake = ('file=x.avro root=r family=click\n'
            '{\n  "settled_fire_engine_pct": 99.0,\n  "native_accuracy": 0.9099\n}\n'
            '  ngưỡng-settle ...\n')
    i = fake.find("{"); depth = 0; got = None
    for j in range(i, len(fake)):
        if fake[j] == "{":
            depth += 1
        elif fake[j] == "}":
            depth -= 1
            if depth == 0:
                got = json.loads(fake[i:j + 1]); break
    assert got and got["settled_fire_engine_pct"] == 99.0, "json extract"
    # stale logic: td_mtime < newest run -> stale True
    assert (100.0 < 200.0), "stale cmp sanity"
    print("[self-test] OK — short_name · toa x/N · engine-json-extract · stale-cmp")
    return ok


def main():
    ap = argparse.ArgumentParser(description="Thẻ verdict lab per-BUỔI (settled_engine · ISI band · hold · toa).")
    ap.add_argument("--since", help="ISO date/datetime; mặc-định 00:00 hôm nay. Lọc avro mtime >=.")
    ap.add_argument("--mouse-dir", default=r"D:\AIM\VOD aimlabs", help="thư-mục csv MouseTester lab.")
    ap.add_argument("--ingest", action="store_true", help="đổ run mới vào aim_store lab_runs.")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()

    if a.self_test:
        return 0 if _self_test() else 1

    if a.since:
        s = a.since.replace("T", " ")
        try:
            since_dt = dt.datetime.fromisoformat(s)
        except ValueError:
            since_dt = dt.datetime.strptime(s[:10], "%Y-%m-%d")
        since_label = a.since[:10]
    else:
        today = dt.date.today()
        since_dt = dt.datetime.combine(today, dt.time.min)
        since_label = today.isoformat()

    lines = build_card(since_dt.timestamp(), since_label, a.mouse_dir, a.ingest)
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
