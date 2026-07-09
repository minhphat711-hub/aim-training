#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""dm_orchestrator.py — DAG runner cho TRỌN guồng phân tích DM v3.5 (nấc-1: CPU DAG).

Thay cảnh doer gõ tuần tự ~14 lệnh: một lệnh chạy cả guồng theo đồ-thị phụ-thuộc,
song-song các nhánh độc-lập, tự nối offset/dead-windows/kills_full đúng RUN-CONTRACT.
Đơn T6 (docs/GIAO_TRINH_KY_NANG_XUYEN_KHAU.md) + lệnh Phát 07-09 02:05 ("build dòng
workflow tối ưu chạy trên toàn bộ mọi lần phân tích VOD thực chiến").

    dm_orchestrator.py --video X.mp4 --mouse mo.csv --tape 106 --out <run-dir> \
                       [--dry-run] [--skip a,b] [--seq] [--resume] [--nice] [--jobs N]

────────────────────────────────  ĐỒ-THỊ (DAG)  ────────────────────────────────
NHÁNH-SYNC   fight_zones ─▶ flash_anchor ┐   (offset_audio → offset_refined/OK|UNRELIABLE)
NHÁNH-PIXEL  death_screen ───────────────┤   (song song từ đầu → death_windows.json)
                                         │
             ┌── xong sync + death (offset_effective + dead_windows sẵn) ──┐
             ▼                                                             ▼
NHÁNH-AUDIO  bullet_audio ‖ windowed_killmark          NHÁNH-SHOT  shot_classifier ‖
                                                        first_shot ‖ preaim ‖
                                                        fire_consistency ‖ duel_classify ‖
                                                        mouse_lograte
                    │                                              │
                    ▼ (windowed_killmark)                          │
              kill_reconcile --emit-kills kills_full.txt           │
                    │                                              │
                    ▼                                              ▼
           guardian_duel ‖ yolo_dx --dead ────────────────────────┘
                                    │
                                    ▼
                             audit_render
       flick_target_fuse (song song, chỉ cần offset+dead) ─┐
       dossier_yolo       (song song, chỉ cần offset)      │
                                    │                       │
                                    ▼                       ▼
                             dossier_path  ◀── (join: kills_full + yolo.csv +
                                                duel_classify.json + bullets.csv)
─────────────────────────────────────────────────────────────────────────────

LUẬT CỨNG nhúng (CLAUDE.md §RUN-CONTRACT DM v3.5 + doer-extract.md):
 • PYTHONUTF8=1 cho MỌI subprocess (Windows cp1252 crash summary tiếng-Việt).
 • SYNC-HC: fight_zones → offset_audio; flash_anchor [OK] → offset_refined là offset
   CHUẨN mọi bước video; [UNRELIABLE] → giữ offset_audio + cảnh báo "frame-tại-click
   đọc-CHIỀU" (CANON §C). match_pct < 60 → cảnh báo offset chưa khóa.
 • dead-windows: nhóm ăn TÊN FILE (shot_classifier/bullet_audio/ftf/tầng-rẻ/guardian/
   dossier_path) = death_windows.json; riêng yolo_dx ăn CHUỖI SỐ --dead <starts,phẩy>.
 • MẪU-SỐ KILL = kills_full (kill_reconcile --emit-kills) → guardian_duel/dossier_path.
 • Số-đối-chứng = CPU-EP: v1 KHÔNG có làn GPU, không cờ GPU nào ở stage đo (yolo_dx/ftf).
 • Guard: VALORANT đang chạy (hoặc --nice) → toàn bộ pool BelowNormal (nhường game).
 • Mỗi stage: start/end + rc + thời-gian vào <out>/_orchestrator.log; stdout →
   <out>/<stage>_stdout.txt. Stage fail → dependent SKIP (ghi chú), stage độc-lập chạy tiếp.
 • --resume: stage có output sẵn thì skip (VẪN đọc output để nạp ctx offset/dead).

Orchestrator CHỈ thay phần GÕ LỆNH. Viết DATA_*.md §0–§7 + eye-triage §4 vẫn là việc doer.
tesseract: các tool cần OCR (kill_reconcile…) tự hardcode full-path — orchestrator khỏi truyền.

Provenance: signatures --help của từng tool (07-09) + DATA_DM_2026-07-06_t106.md (lệnh thật).
"""
import argparse
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, FIRST_COMPLETED, wait
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]            # D:\AIM
ONNX_DEFAULT = REPO / "best.onnx"
PY = sys.executable                                    # venv python (đang chạy orchestrator)

# ── hằng recipe (không rải magic number) ──
RESPAWN_S = "2.0"          # yolo_dx dead-gate respawn (Phát duyệt lô §2 07-06)
CYCLE_MS = "auto"          # bullet_audio tự nhận súng từ cadence
SYNC_MIN_MATCH = 60.0      # match% ≳60 mới khóa offset
FLASH_N = 8                # flash_anchor số click lấy muzzle-flash (default tool)
BELOW_NORMAL = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)  # Windows only

S = "skills"
def _t(*p): return str(REPO.joinpath(*p))
TOOL = {
    "fight_zones":  _t(S, "fight-zones", "scripts", "fight_zones.py"),
    "flash_anchor": _t("tools", "flash_anchor.py"),
    "death_screen": _t(S, "flick-path", "scripts", "death_screen.py"),
    "shot_classifier": _t(S, "fight-zones", "scripts", "shot_classifier.py"),
    "first_shot":   _t(S, "flick-path", "scripts", "first_shot.py"),
    "preaim":       _t(S, "flick-path", "scripts", "preaim.py"),
    "fire_consistency": _t(S, "flick-path", "scripts", "fire_consistency.py"),
    "duel_classify": _t(S, "flick-path", "scripts", "duel_classify.py"),
    "mouse_lograte": _t(S, "flick-path", "scripts", "mouse_lograte.py"),
    "bullet_audio": _t("tools", "bullet_audio.py"),
    "windowed_killmark": _t(S, "flick-path", "scripts", "windowed_killmark.py"),
    "kill_reconcile": _t("tools", "kill_reconcile.py"),
    "guardian_duel": _t(S, "flick-path", "scripts", "guardian_duel.py"),
    "yolo_dx":      _t(S, "yolo-dx", "scripts", "yolo_dx.py"),
    "audit_render": _t(S, "yolo-dx", "scripts", "audit_render.py"),
    "flick_target_fuse": _t(S, "flick-path", "scripts", "flick_target_fuse.py"),
    "dossier_yolo": _t(S, "flick-path", "scripts", "dossier_yolo.py"),
    "dossier_path": _t(S, "flick-path", "scripts", "dossier_path.py"),
}

# ── bảng DAG ── (cmd = token list; token {..} format từ ctx+job; out = sentinel resume;
#    post = producer nạp ctx: fz→offset_audio, flash→offset, death→dead_starts/dead_file)
STAGES = [
    dict(name="fight_zones", deps=[], out="fz/fight_zones.json", post="fz",
         cmd=["fight_zones", "--mouse", "{mouse}", "--video", "{video}", "--out", "{run}/fz"]),
    dict(name="flash_anchor", deps=["fight_zones"], out="flash_anchor.json", post="flash",
         cmd=["flash_anchor", "--video", "{video}", "--mouse", "{mouse}",
              "--offset", "{offset_audio}", "--n", str(FLASH_N), "--out", "{run}/flash_anchor.json"]),
    dict(name="death_screen", deps=[], out="death/death_windows.json", post="death",
         cmd=["death_screen", "--video", "{video}", "--out", "{run}/death"]),

    dict(name="bullet_audio", deps=["flash_anchor", "death_screen"], out="audio/summary.json",
         cmd=["bullet_audio", "--video", "{video}", "--mouse", "{mouse}", "--offset", "{offset}",
              "--cycle-ms", CYCLE_MS, "--dead-windows", "{dead_file}", "--out", "{run}/audio"]),
    dict(name="windowed_killmark", deps=["flash_anchor"], out="kills.txt",
         cmd=["windowed_killmark", "--video", "{video}", "--mouse", "{mouse}",
              "--offset", "{offset}", "--out", "{run}/kills.txt"]),
    dict(name="shot_classifier", deps=["flash_anchor", "death_screen"], out="shot_classifier.json",
         cmd=["shot_classifier", "{mouse}", "--video", "{video}", "--dead-windows", "{dead_file}",
              "--offset", "{offset}", "--out", "{run}/shot_classifier.json"]),
    dict(name="first_shot", deps=["flash_anchor", "death_screen"], out="first_shot.json",
         cmd=["first_shot", "--mouse", "{mouse}", "--offset", "{offset}",
              "--dead-windows", "{dead_file}", "--out", "{run}/first_shot.json"]),
    dict(name="preaim", deps=["flash_anchor", "death_screen"], out="preaim.json",
         cmd=["preaim", "--mouse", "{mouse}", "--offset", "{offset}",
              "--dead-windows", "{dead_file}", "--out", "{run}/preaim.json"]),
    dict(name="fire_consistency", deps=["flash_anchor", "death_screen"], out="fire_consistency.json",
         cmd=["fire_consistency", "--mouse", "{mouse}", "--offset", "{offset}",
              "--dead-windows", "{dead_file}", "--out", "{run}/fire_consistency.json"]),
    dict(name="duel_classify", deps=["flash_anchor", "death_screen"], out="duel_classify.json",
         cmd=["duel_classify", "--mouse", "{mouse}", "--offset", "{offset}",
              "--dead-windows", "{dead_file}", "--out", "{run}/duel_classify.json"]),
    dict(name="mouse_lograte", deps=[], out="mouse_lograte_stdout.txt",
         cmd=["mouse_lograte", "--mouse", "{mouse}"]),

    dict(name="kill_reconcile", deps=["windowed_killmark"], out="kills_full.txt",
         cmd=["kill_reconcile", "--video", "{video}", "--km", "{run}/kills.txt", "--banners",
              "--emit-kills", "{run}/kills_full.txt", "--out", "{run}/kill_reconcile.csv"]),
    dict(name="guardian_duel", deps=["kill_reconcile", "death_screen"], out="guardian_duel.json",
         cmd=["guardian_duel", "--video", "{video}", "--mouse", "{mouse}",
              "--killtimes", "{run}/kills_full.txt", "--dead-windows", "{dead_file}",
              "--json", "{run}/guardian_duel.json"]),
    dict(name="yolo_dx", deps=["flash_anchor", "death_screen"], out="yolo_frames.json",
         cmd=["yolo_dx", "--video", "{video}", "--mouse", "{mouse}", "--offset", "{offset}",
              "--onnx", "{onnx}", "--out", "{run}/yolo.csv", "--framedir", "{run}/yolo_frames",
              "--dead", "{dead_starts}", "--respawn", RESPAWN_S]),

    dict(name="audit_render", deps=["yolo_dx"], out="audit_audit.csv",
         cmd=["audit_render", "--frames-json", "{run}/yolo_frames.json", "--onnx", "{onnx}",
              "--framedir", "{run}/yolo_frames", "--out-prefix", "{run}/audit"]),
    dict(name="flick_target_fuse", deps=["flash_anchor", "death_screen"], out="ftf.json",
         cmd=["flick_target_fuse", "--video", "{video}", "--mouse", "{mouse}", "--onnx", "{onnx}",
              "--out", "{run}/ftf.csv", "--offset", "{offset}", "--dead-windows", "{dead_file}"]),
    dict(name="dossier_yolo", deps=["flash_anchor"], out="DOSSIER_yolo_{tape}.png",
         cmd=["dossier_yolo", "--video", "{video}", "--mouse", "{mouse}", "--offset", "{offset}",
              "--onnx", "{onnx}", "--out", "{run}/DOSSIER_yolo_{tape}.png"]),
    dict(name="dossier_path",
         deps=["flash_anchor", "death_screen", "kill_reconcile", "yolo_dx",
               "duel_classify", "bullet_audio"], out="DOSSIER_pathv3_{tape}.png",
         cmd=["dossier_path", "--video", "{video}", "--mouse", "{mouse}", "--offset", "{offset}",
              "--km", "{run}/kills_full.txt", "--dead-windows", "{dead_file}", "--onnx", "{onnx}",
              "--yolo-csv", "{run}/yolo.csv", "--duel-json", "{run}/duel_classify.json",
              "--bullets", "{run}/audio/bullets.csv", "--out", "{run}/DOSSIER_pathv3_{tape}.png"]),
]

_LOG_LOCK = threading.Lock()


def log(log_path, msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    with _LOG_LOCK:
        print(line, flush=True)
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")


def read_json(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return None


def make_fmt(job, ctx, dry=False):
    """token-format map: paths luôn có; offset/dead = placeholder khi dry-run/chưa nạp."""
    ph = lambda k, d: (d if dry and k not in ctx else ctx.get(k, d))
    return {
        "py": PY, "run": str(job["run"]), "video": job["video"], "mouse": job["mouse"],
        "tape": job["tape"], "onnx": job["onnx"],
        "offset_audio": str(ph("offset_audio", "<OFFSET_AUDIO>")),
        "offset": str(ph("offset", "<OFFSET>")),
        "dead_file": str(ph("dead_file", str(job["run"] / "death" / "death_windows.json"))),
        "dead_starts": str(ph("dead_starts", "<DEAD_STARTS>")),
    }


def build_argv(stage, job, ctx, dry=False):
    fmt = make_fmt(job, ctx, dry)
    toks = [PY] + [TOOL.get(stage["cmd"][0], stage["cmd"][0])] + \
           [t.format(**fmt) for t in stage["cmd"][1:]]
    # yolo_dx --dead "" (0 cửa chết) = float('') crash → bỏ cặp cờ rỗng (hiếm trên DM thật)
    # ponytail: chỉ lọc --dead value rỗng; dry-run giữ placeholder "<DEAD_STARTS>".
    out = []
    i = 0
    while i < len(toks):
        if toks[i] == "--dead" and i + 1 < len(toks) and toks[i + 1] == "":
            i += 2
            continue
        out.append(toks[i]); i += 1
    return out


def resolve_out(stage, job):
    return job["run"] / stage["out"].format(tape=job["tape"])


# ── producers nạp ctx (chạy cả khi stage được resume/skip nếu output sẵn) ──
def post_fz(job, ctx):
    d = read_json(job["run"] / "fz" / "fight_zones.json")
    sync = (d or {}).get("sync", {}) if d else {}
    ctx["offset_audio"] = sync.get("offset_s")
    ctx["match_pct"] = sync.get("match_pct")
    if ctx["offset_audio"] is None:
        raise ValueError("fight_zones.json không có sync.offset_s")
    if (ctx["match_pct"] or 0) < SYNC_MIN_MATCH:
        ctx["_warn_sync"] = (f"match_pct={ctx['match_pct']} < {SYNC_MIN_MATCH} — "
                             "offset CHƯA khóa chắc; cân nhắc muzzle-flash --anchor (§1 DATA)")


def post_flash(job, ctx):
    d = read_json(job["run"] / "flash_anchor.json")
    if not d:
        raise ValueError("flash_anchor.json rỗng/hỏng")
    if d.get("reliable") and d.get("offset_refined") is not None:
        ctx["offset"] = d["offset_refined"]
        ctx["_sync_note"] = f"SYNC-HC [OK] offset_refined={d['offset_refined']}"
    else:
        ctx["offset"] = ctx.get("offset_audio")
        ctx["_sync_note"] = (f"SYNC-HC [UNRELIABLE] giữ offset_audio={ctx.get('offset_audio')} — "
                             "mọi số frame-tại-click ĐỌC-CHIỀU (CANON §C)")


def post_death(job, ctx):
    d = read_json(job["run"] / "death" / "death_windows.json")
    if not isinstance(d, list):
        raise ValueError("death_windows.json không phải list [[t0,t1],...]")
    ctx["dead_file"] = str(job["run"] / "death" / "death_windows.json")
    ctx["dead_starts"] = ",".join(f"{w[0]}" for w in d)
    ctx["n_dead"] = len(d)


POSTS = {"fz": post_fz, "flash": post_flash, "death": post_death}


def run_stage(name, argv, env, run_dir, below_normal, log_path):
    t0 = time.time()
    log(log_path, f"START {name}: {' '.join(argv)}")
    flags = BELOW_NORMAL if (below_normal and os.name == "nt") else 0
    try:
        proc = subprocess.run(argv, cwd=str(run_dir), env=env,
                              capture_output=True, text=True,
                              encoding="utf-8", errors="replace",
                              creationflags=flags)
        rc = proc.returncode
        (run_dir / f"{name}_stdout.txt").write_text(
            (proc.stdout or "") + "\n---STDERR---\n" + (proc.stderr or ""), encoding="utf-8")
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-1:] or [""]
    except Exception as e:
        rc, tail = 99, [f"launch-fail: {e}"]
    dur = time.time() - t0
    log(log_path, f"END   {name}: rc={rc} {dur:.1f}s | {tail[0][:120]}")
    return rc, dur


def print_dag(job):
    print(__doc__.split("ĐỒ-THỊ")[1].split("LUẬT CỨNG")[0])
    print("=== STAGE PLAN (dry-run, offset/dead = placeholder) ===")
    for s in STAGES:
        argv = build_argv(s, job, {}, dry=True)
        deps = ",".join(s["deps"]) or "(none)"
        print(f"\n▸ {s['name']}  ⟵ {deps}")
        print("    " + " ".join(argv))


def execute(job, args):
    run = job["run"]
    run.mkdir(parents=True, exist_ok=True)
    log_path = run / "_orchestrator.log"
    env = {**os.environ, "PYTHONUTF8": "1"}
    below_normal = args.nice or valorant_running()
    if below_normal:
        log(log_path, "GUARD: BelowNormal (VALORANT chạy hoặc --nice) — pool nhường CPU")
    log(log_path, f"RUN tape={job['tape']} jobs={1 if args.seq else args.jobs} "
                  f"onnx={job['onnx']}")

    smap = {s["name"]: s for s in STAGES}
    forced = set(args.skip)
    ctx = {}
    done, failed, blocked = set(), set(), set()
    remaining = {s["name"] for s in STAGES}
    inflight = {}                      # future -> name

    def _post(name):
        s = smap[name]
        if s.get("post"):
            try:
                POSTS[s["post"]](job, ctx)
                if ctx.get("_sync_note"):
                    log(log_path, ctx.pop("_sync_note"))
                if ctx.get("_warn_sync"):
                    log(log_path, "WARN " + ctx.pop("_warn_sync"))
            except Exception as e:
                log(log_path, f"WARN post {name} lỗi nạp ctx: {e}")
                return False
        return True

    def try_submit(ex):
        for name in sorted(remaining):
            s = smap[name]
            if any(d in failed or d in blocked for d in s["deps"]):
                blocked.add(name); remaining.discard(name)
                bad = [d for d in s["deps"] if d in failed or d in blocked]
                log(log_path, f"SKIP  {name}: dep hỏng ({','.join(bad)})")
                continue
            if not all(d in done for d in s["deps"]):
                continue
            outp = resolve_out(s, job)
            if name in forced:
                remaining.discard(name)
                if outp.exists() and _post(name):
                    done.add(name); log(log_path, f"SKIP  {name}: --skip (output sẵn, ctx nạp)")
                else:
                    blocked.add(name); log(log_path, f"SKIP  {name}: --skip (KHÔNG có output → chặn downstream)")
                continue
            if args.resume and outp.exists():
                remaining.discard(name)
                if _post(name):
                    done.add(name); log(log_path, f"RESUME {name}: output sẵn → bỏ qua chạy")
                else:
                    failed.add(name); log(log_path, f"RESUME {name}: output có nhưng ctx nạp lỗi")
                continue
            argv = build_argv(s, job, ctx)
            remaining.discard(name)
            fut = ex.submit(run_stage, name, argv, env, run, below_normal, log_path)
            inflight[fut] = name

    with ThreadPoolExecutor(max_workers=1 if args.seq else args.jobs) as ex:
        # ponytail: ThreadPool (không ProcessPool) — stage = subprocess.run (I/O-bound
        # trên tiến-trình con); threads tránh pickle argv/env + để ctx sống shared-memory.
        try_submit(ex)
        while inflight:
            fdone, _ = wait(list(inflight), return_when=FIRST_COMPLETED)
            for fut in fdone:
                name = inflight.pop(fut)
                rc, _dur = fut.result()
                if rc == 0:
                    done.add(name) if _post(name) else failed.add(name)
                else:
                    failed.add(name)
            try_submit(ex)

    headline(job, ctx, done, failed, blocked, log_path)
    return 0 if not failed else 1


def valorant_running():
    if os.name != "nt":
        return False
    try:
        out = subprocess.run(["tasklist"], capture_output=True, text=True,
                             encoding="utf-8", errors="replace").stdout or ""
        return "valorant" in out.lower()
    except Exception:
        return False


def _pct(k, n):
    return f"{k}/{n} = {100.0*k/n:.1f}%" if n else "n/a"


def headline(job, ctx, done, failed, blocked, log_path):
    run = job["run"]
    lines = ["", "══════════════ HEADLINE (tiện đọc — DATA_*.md §0-§7 mới là bản ghi) ══════════════"]
    lines.append(ctx.get("_sync_note_final",
                 f"sync: offset={ctx.get('offset')} (audio={ctx.get('offset_audio')}) "
                 f"match={ctx.get('match_pct')}%  | dead-windows={ctx.get('n_dead')}"))
    kf = run / "kills_full.txt"
    kf = kf if kf.exists() else run / "kills.txt"
    if kf.exists():
        n_kill = len([x for x in kf.read_text(encoding="utf-8").split() if x])
        lines.append(f"n_kill ({kf.name}): {n_kill}")
    fc = read_json(run / "fire_consistency.json")
    if fc:
        lines.append(f"settled-fire: {_pct(fc.get('settled_fire',0), fc.get('n_flick',0))}"
                     f" (ratio_pct={fc.get('ratio_pct')})")
    au = read_json(run / "audio" / "summary.json")
    if au:
        lines.append(f"audio: burst%={au.get('pct_burst')} tap%={au.get('pct_tap')} "
                     f"cadence_med={au.get('cycle_measured_median')}ms weapon={au.get('weapon_auto')} "
                     f"silent_live={au.get('silent_live')}")
    gd = read_json(run / "guardian_duel.json")
    if gd:
        lines.append(f"guardian: fsk={_pct(gd.get('fsk',0), gd.get('n_matched',0))} "
                     f"kills={gd.get('n_kills')} floating={gd.get('floating_n')}")
    pa = read_json(run / "preaim.json")
    if pa:
        lines.append(f"pre-aim: {_pct(pa.get('good_preaim',0), pa.get('n',0))}")
    ok = sorted(done); fl = sorted(failed); bl = sorted(blocked)
    lines.append(f"stages OK={len(ok)}  FAIL={fl or '—'}  SKIP/blocked={bl or '—'}")
    lines.append("→ Viết DATA_*.md §0-§7 + eye-triage §4 (marker AUTO) = việc doer/agent.")
    lines.append("═" * 84)
    for ln in lines:
        log(log_path, ln)


def main():
    ap = argparse.ArgumentParser(description="DAG runner guồng phân tích DM v3.5 (CPU nấc-1)")
    ap.add_argument("--video", required=True)
    ap.add_argument("--mouse", required=True)
    ap.add_argument("--tape", required=True, help="id tape (vd 106) — nhãn artifact/log")
    ap.add_argument("--out", required=True, help="run-dir (tạo nếu chưa có)")
    ap.add_argument("--onnx", default=str(ONNX_DEFAULT))
    ap.add_argument("--dry-run", action="store_true", help="in DAG + kế-hoạch lệnh rồi thoát")
    ap.add_argument("--skip", default="", help="tên stage phẩy-cách bỏ chạy (dùng output sẵn nếu có)")
    ap.add_argument("--seq", action="store_true", help="chạy tuần-tự (jobs=1) để debug")
    ap.add_argument("--resume", action="store_true", help="stage có output sẵn → skip")
    ap.add_argument("--nice", action="store_true", help="ép BelowNormal (nhường CPU cho game/tập)")
    ap.add_argument("--jobs", type=int, default=4, help="số stage song song tối đa")
    a = ap.parse_args()

    for f in (a.video, a.mouse, a.onnx):
        if not Path(f).exists():
            ap.error(f"không thấy: {f}")
    unknown = [s for s in a.skip.split(",") if s and s not in {x["name"] for x in STAGES}]
    if unknown:
        ap.error(f"--skip tên lạ: {unknown}")

    job = {"video": str(Path(a.video)), "mouse": str(Path(a.mouse)), "tape": a.tape,
           "run": Path(a.out), "onnx": str(Path(a.onnx))}
    a.skip = [s for s in a.skip.split(",") if s]

    if a.dry_run:
        print_dag(job)
        return 0
    return execute(job, a)


if __name__ == "__main__":
    sys.exit(main())
