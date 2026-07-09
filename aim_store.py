#!/usr/bin/env python3
"""aim_store.py — KHO PER-SHOT TRUONG-TON (SQLite stdlib, KHONG pyarrow/pandas).

Muc-dich: gom moi run DM (NHIP-1 outputs) vao MOT database ben-vung de query xuyen-tape/xuyen-run,
mang theo def_sig (chu-ky dinh-nghia-metric) + tape + run_id o MOI bang -> so-sanh apples-to-apples
qua nhieu buoi, khong lo output-dir bi wipe/xoa.

Chi dung STDLIB (sqlite3 + csv + json + argparse) — KHONG can pip them gi. Data = SQLite file
D:/AIM/store/aim_store.sqlite (dir tu-tao).

── LENH ──
  ingest  --run-dir DIR --tape TAG --offset F [--def-sig S] [--db PATH]
      Doc 6 nguon trong DIR/<tape>/ ... KHONG, thuc-te DIR = thu-muc CHUA <tape>/ (vd dm_run_0702),
      nen doc DIR/<tape>/{yolo.csv, ftf.csv, km, duel_classify.json, shot_classifier.json,
      death/death_windows.json HOAC death_<n>/... fallback}. Parse per-shot -> bang shots/openers/
      phases/kills/deaths, moi hang mang run_id+tape+def_sig. IDEMPOTENT: ingest lai cung
      (tape,def_sig,run_dir) KHONG nhan doi (xoa hang cu cua run_id do roi ghi lai).
  stats  [--db PATH]
      Dem moi bang theo tape (+ tong).
  query  --sql "SELECT ..." [--db PATH]
      Chay SQL doc-only, in bang ket-qua dang cot.
  pool   --metric X [--where "..."] [--db PATH]
      Xuat per-tape k/n cho MOT con-neo (proportion) + chuoi SAN-DAN "k1/n1 k2/n2 k3/n3"
      cho aim-power pooled-CI. Metric: cbc_2src · settled_low · opener_on_head (openers place-usable,
      dead-filt) · trade · re_death (deaths+kills) · settled_fire (fire_consistency mouse-native, runs)
      · fsk (guardian_duel window-matched, runs — can guardian_duel.json). one_tap => "KHONG du du-lieu"
      (phases.kill NULL + chi n>=2). Tool CHI xuat k/n, KHONG phan-xu (aim-power lo CI/power).
  reconcile [--tape t73] [--out PATH] [--db PATH]
      Doi-chieu per-shot 3 nguon dead: A=shot_classifier label DEAD · B=shot trong death-window ·
      C=yolo flag dead_*. In bang mismatch + dem tong, xuat reconcile_report.md (audit tu-dong
      PENDING#3 — lo vu t73 A/B/C=27/30/55). KHONG phan-xu; mismatch = can mat Phat soi.
  ingest-lab (--from-curves | --json FILE) [--curve-dir DIR] [--db PATH]
      LAB (AimLab) — bang RIENG `lab_runs`, KHONG dung 6 bang DM tren. 1 hang = 1 run avro.
      --from-curves: backfill tu outputs/lab_curve/{lab_curve,shot60_curve,track_curve}.csv
        (mapping day-du + def_sig theo nguon o docstring cmd_ingest_lab). REPLACE INTO idempotent.
      --json FILE: insert/replace 1 row tu dict {cot: gia-tri} (key la = loi ro-rang; thieu run_key = loi).
      Cot nguon chua co (over/under/perfect/isi/hold*) = NULL, khong bia.
  pool-lab --metric COT [--where "..."] [--per-task] [--db PATH]
      Pool 1 cot lab_runs -> mean + n + min/max (cot %: acc/settled_engine_pct/... in .1f). --per-task
      nhom theo task. Du dan aim-power. --where chan token ghi (giong pool/query).
  ingest-phases --metrics DOSSIER4_*_metrics.json --tape T --def-sig S [--offset-flag OK|UNRELIABLE] [--db PATH]
      PHIEU VANG #5 (07-09) — ingest per-pha dossier-v4 vao bang RIENG `phases_v4` (KHONG dung 6 bang
      DM). IDEMPOTENT: re-ingest cung tape = replace (xoa theo tape roi ghi). --offset-flag bo trong ->
      doc tu provenance.offset_flag trong JSON. ★ LUAT TROI #5 (Phat 07-09): phases_v4 CHI CHUA SO THO
      per-pha — CAM MOI COT NHAN CHAN DOAN (signature/benh/pn02/TM12...); nhan suy dien TINH LAI TUOI
      moi buoi phan tich, KHONG dong bang vao kho.
  pool-phases [--where "<sql doc-only>"] [--db PATH]
      In bang gop phases_v4 (loc --where) + footer win-rate per (def_sig, tape) — win = outcome co
      'THẮNG'. KHONG tron def_sig (vandal/sheriff mau-so khac). Chieu cot rieng -> dung `query --sql`.

── SCHEMA (tom-tat) ──
  runs(run_id PK, tape, def_sig, offset, run_dir, ingested_at, n_shots, n_kills,
       settled_fire_k, settled_fire_n, settled_variant, fsk_k, fsk_n)   -- 5 cot cuoi = pool run-based §2.3
  shots(run_id, tape, def_sig, shot_idx, t_mouse, t_video, flag, conf, dx_px, dx_head_px, label, dead_src, hold_ms)
  openers(run_id, tape, def_sig, opener_idx, t_video, nclick, placement, shape, flag, cbc_2src, still_moving, pose_ok, hold_ms)
  phases(run_id, tape, def_sig, phase_idx, n, dmed, xzone, pattern, opener_cps, vt, rr, rev_soft, kill)
  kills(run_id, tape, def_sig, kill_idx, t_video, matched)
  (hold_ms = join audio/bullets.csv t_video<->t_down_video ±0.05s, khong match -> NULL;
   kills.matched = window-matched 1/0 — guardian_duel.json hien CHI co counts -> NULL, cho per-kill data)
  deaths(run_id, tape, def_sig, death_idx, t0, t1)
  (run_id = md5(tape|def_sig|abspath(run_dir)) — on dinh, cho phep re-ingest idempotent)
  phases_v4(tape, pha, v0, outcome, died, trade, ctx, confirm_ms, flick_ms, overshoot_px, micro_n,
       on_head_pct, on_body_pct, enemy_spd_p50/p90, doors_total/wasted, clicks_in_door,
       prephase_peak_cps, n_bullets, pre_aimed, reaction_ms, track_obs, track_interp_pct,
       track_derive_pct, offset_flag, def_sig, src_json, ingested_at)  -- PK (tape,pha)
  ★ phases_v4 = SO THO per-pha dossier-v4 (PHIEU VANG #5). CAM cot nhan chan doan (luat troi #5).
    Ten '_v4' vi bang 'phases' DA co (duel_classify) — bang moi KHONG dung bang cu.

── GHI CHU POOL denominator (opener metric) — DENOM-SWITCH W16 (§4 canon on-head, Phat 07-06) ──
  cbc_2src/settled_low/opener_on_head: denom CHON theo tung tape:
    - tape co du-lieu pose_ok (>=1 opener pose_ok NON-NULL, ingest tu W14) -> denom = `pose_ok=1`
      (loai dung opener pose-suspect crouch/nhay/ragdoll — khop tinh-than assessable cua flick_target_fuse).
    - tape TOAN pose_ok NULL (ingest cu truoc W14) -> denom = `flag IN ('ok','low_coverage')` (hanh-vi cu).
  Pool line in RO cot `denom` = variant (`pose_ok` / `legacy-flag`) per-tape; POOL-PASTE tach theo variant
  neu tron. Corpus 0702 usable==pose_ok gan khop (chi lech multi_at_shot/pose-suspect nho).
  ⚠ CANON on-head% = (a) ftf pose-ok + DEAD-GATED (block `dead_gated` trong ftf.json) — store openers KHONG
    co dead-window gate nen con-so pool day = on-head NON-dead-gated (khac mau-so vai opener) -> doc-CHIEU
    cross-check, dung so thang MUC voi canon (a).

Xem D:/AIM/store/README_STORE.md cho schema day-du + vi-du query.
"""
import argparse
import bisect
import csv
import hashlib
import json
import os
import sqlite3
import sys
import time

DEFAULT_DB = "D:/AIM/store/aim_store.sqlite"
DEFAULT_DEF_SIG = "v3.4-clean"

TABLES = ["shots", "openers", "phases", "kills", "deaths"]

DEFAULT_RECON_REPORT = "D:/AIM/store/reconcile_report.md"

# Cua-so trade / re_death (giay). Doi bang co truoc con-so; sua = doi-dinh-nghia-metric (qua cong doer/judge).
TRADE_WINDOW_S = 2.0   # death.t0 <= 2s SAU mot kill -> ta giet roi bi giet lai ngay = traded
REDEATH_WINDOW_S = 6.0  # death.t0 < (respawn-end death truoc + 6s) = chet lai qua nhanh sau respawn

# ── DANH-BA METRIC POOL ──
# Moi metric la PROPORTION k/n cho aim-power pool. Cot 'kind':
#   'opener' -> tinh tu bang openers (denominator = openers place-usable & dead-filt)
#   'death'  -> tinh tu deaths (+kills)  |  'na' -> bang chua du cot -> in "KHONG du du-lieu"
# 'need'  = con-so cot bat-buoc de metric tin duoc; thieu -> bao KHONG du.
POOL_METRICS = {
    "cbc_2src": {
        "kind": "opener",
        "desc": "opener chest/off + tay-CON-BAY (fired-before-settle 2-src) / denom pose_ok=1 (fallback flag-usable)",
    },
    "settled_low": {
        "kind": "opener",
        "desc": "opener chest/off + tay-DA-settle (placement/aim-doc thap) / denom pose_ok=1 (fallback flag-usable)",
    },
    "opener_on_head": {
        "kind": "opener",
        "desc": "opener tam-vao-DAU (placement=head) / denom pose_ok=1 (fallback flag-usable). "
                "NON-dead-gated -> doc-CHIEU cross-check; canon (a) = ftf.json dead_gated",
    },
    "one_tap": {
        "kind": "na",
        "desc": "kill 1-click / kill — CAN phases.kill (window-match) HOAC phase-end de gan kill<->pha; "
                "duel_classify chay KHONG --killtimes => phases.kill toan NULL + phases chi n>=2 (khong co pha 1-click) "
                "=> KHONG du du-lieu trong store",
    },
    "settled_fire": {
        "kind": "run",
        "desc": "settled-fire (fire_consistency mouse-native): opener tay-DA-do / opener co-timing (n_flick). "
                "denom KHAC settled_low (fire_consistency n_flick, KHONG phai openers place-usable). "
                "variant legacy/deadgated -> loc bang --where \"settled_variant='legacy'\"",
    },
    "fsk": {
        "kind": "run",
        "desc": "phat-dau-giet window-matched (guardian_duel fsk CHUAN 07-06): fsk_k / n_matched "
                "(cung populace KILL/DEATH). CAN guardian_duel.json (chay guardian_duel --json). "
                "KHONG tron fsk-legacy trong cung pool",
    },
    "trade": {
        "kind": "death",
        "desc": f"death bat dau <= {TRADE_WINDOW_S:g}s SAU mot kill (ta giet roi bi traded) / tong death",
    },
    "re_death": {
        "kind": "death",
        "desc": f"death bat dau < {REDEATH_WINDOW_S:g}s sau respawn-end (death.t1) cua death lien-truoc / tong death",
    },
}


# ─────────────────────────── helpers ───────────────────────────
def _fnum(v):
    """CSV cell -> float hoac None (chuoi rong / 'n/a' / khong-parse-duoc -> None)."""
    if v is None:
        return None
    s = str(v).strip()
    if s == "" or s.lower() in ("n/a", "none", "null", "nan"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _fint(v):
    f = _fnum(v)
    return None if f is None else int(round(f))


def _sstr(v):
    """CSV cell -> str hoac None (rong -> None)."""
    if v is None:
        return None
    s = str(v).strip()
    return s if s != "" else None


def _fbool(v):
    """'True'/'False'/'1'/'0' -> int 0/1 hoac None. (SQLite khong co bool that.)"""
    if v is None:
        return None
    s = str(v).strip().lower()
    if s in ("true", "1", "yes", "y"):
        return 1
    if s in ("false", "0", "no", "n"):
        return 0
    if isinstance(v, bool):
        return 1 if v else 0
    return None


def run_id_of(tape, def_sig, run_dir):
    """ID on-dinh cho (tape, def_sig, run_dir tuyet-doi). Cho phep re-ingest idempotent."""
    key = f"{tape}|{def_sig}|{os.path.abspath(run_dir)}".lower()
    return hashlib.md5(key.encode("utf-8")).hexdigest()[:16]


# ─────────────────────────── schema ───────────────────────────
def ensure_schema(conn):
    c = conn.cursor()
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS runs (
            run_id          TEXT PRIMARY KEY,
            tape            TEXT NOT NULL,
            def_sig         TEXT NOT NULL,
            offset          REAL,
            run_dir         TEXT,
            ingested_at     TEXT,
            n_shots         INTEGER,
            n_kills         INTEGER,
            settled_fire_k  INTEGER,   -- fire_consistency settled_fire (tay-đã-đỗ, mouse-native) — tử
            settled_fire_n  INTEGER,   -- n_flick (opener có timing) — mẫu-số
            settled_variant TEXT,      -- 'legacy' (không dead-gate) / 'deadgated' — nguồn fire_consistency.json
            fsk_k           INTEGER,   -- guardian_duel fsk window-matched (CHUẨN 07-06) — tử
            fsk_n           INTEGER    -- n_matched (kill window-matched cùng populace KILL/DEATH) — mẫu
        );
        CREATE TABLE IF NOT EXISTS shots (
            run_id      TEXT NOT NULL,
            tape        TEXT NOT NULL,
            def_sig     TEXT NOT NULL,
            shot_idx    INTEGER,
            t_mouse     REAL,
            t_video     REAL,
            flag        TEXT,
            conf        REAL,
            dx_px       REAL,
            dx_head_px  REAL,
            label       TEXT,
            dead_src    TEXT
        );
        CREATE TABLE IF NOT EXISTS openers (
            run_id       TEXT NOT NULL,
            tape         TEXT NOT NULL,
            def_sig      TEXT NOT NULL,
            opener_idx   INTEGER,
            t_video      REAL,
            nclick       INTEGER,
            placement    TEXT,
            shape        TEXT,
            flag         TEXT,
            cbc_2src     INTEGER,
            still_moving INTEGER,
            pose_ok      INTEGER   -- ftf pose_ok (1/0/NULL) — denom on-head chuẩn = pose_ok, KHÔNG chỉ flag (§2.7)
        );
        CREATE TABLE IF NOT EXISTS phases (
            run_id      TEXT NOT NULL,
            tape        TEXT NOT NULL,
            def_sig     TEXT NOT NULL,
            phase_idx   INTEGER,
            n           INTEGER,
            dmed        REAL,
            xzone       TEXT,
            pattern     TEXT,
            opener_cps  REAL,
            vt          REAL,
            rr          REAL,
            rev_soft    INTEGER,
            kill        TEXT
        );
        CREATE TABLE IF NOT EXISTS kills (
            run_id    TEXT NOT NULL,
            tape      TEXT NOT NULL,
            def_sig   TEXT NOT NULL,
            kill_idx  INTEGER,
            t_video   REAL
        );
        CREATE TABLE IF NOT EXISTS deaths (
            run_id     TEXT NOT NULL,
            tape       TEXT NOT NULL,
            def_sig    TEXT NOT NULL,
            death_idx  INTEGER,
            t0         REAL,
            t1         REAL
        );
        CREATE INDEX IF NOT EXISTS ix_shots_tape   ON shots(tape, def_sig);
        CREATE INDEX IF NOT EXISTS ix_openers_tape ON openers(tape, def_sig);
        CREATE INDEX IF NOT EXISTS ix_phases_tape  ON phases(tape, def_sig);
        CREATE INDEX IF NOT EXISTS ix_kills_tape   ON kills(tape, def_sig);
        CREATE INDEX IF NOT EXISTS ix_deaths_tape  ON deaths(tape, def_sig);

        -- ── LAB (AimLab) — bang RIENG, khong dung 6 bang DM tren ──
        -- 1 hang = 1 run AimLab (avro). Nguon avro-daily/shot60/track (xem cmd_ingest_lab docstring).
        CREATE TABLE IF NOT EXISTS lab_runs (
            run_key             TEXT PRIMARY KEY,
            date                TEXT,
            task                TEXT,
            task_id             INTEGER,
            play_id             TEXT,
            def_sig             TEXT,
            score               REAL,
            shots               INTEGER,
            hits                INTEGER,
            acc                 REAL,
            settled_engine_pct  REAL,
            speed_at_fire_med   REAL,
            dx_at_fire_med      REAL,
            fire_while_moving_pct REAL,
            family              TEXT,
            over_native         REAL,
            under_native        REAL,
            perfect_native      REAL,
            isi_p50             REAL,
            hold_p50            REAL,
            hold_ge_cycle_pct   REAL,
            src                 TEXT,
            ingested_at         TEXT
        );
        CREATE INDEX IF NOT EXISTS ix_lab_task ON lab_runs(task);

        -- ── phases_v4 (dossier-v4 per-pha, PHIEU VANG #5) — SO THO, CAM nhan chan doan ──
        -- 1 hang = 1 pha (d01..dNN) tu DOSSIER4_*_metrics.json. Ten '_v4' de KHONG dung bang 'phases' cu.
        CREATE TABLE IF NOT EXISTS phases_v4 (
            tape               TEXT NOT NULL,
            pha                TEXT NOT NULL,   -- d01..dNN
            v0                 REAL,            -- moc bat dau pha (giay-video)
            outcome            TEXT,            -- THANG-KILL / THUA-CHET / no-kill (nhan MAY-DO, khong chan doan)
            died               INTEGER,         -- 0/1 death-window mo trong pha / <=2s sau
            trade              INTEGER,         -- 0/1
            ctx                TEXT,            -- nguoi / sau-chet / sau-kill (trang-thai vao pha)
            confirm_ms         REAL,            -- am = bop-truoc-do
            flick_ms           REAL,
            overshoot_px       REAL,
            micro_n            INTEGER,
            on_head_pct        REAL,
            on_body_pct        REAL,
            enemy_spd_p50      REAL,
            enemy_spd_p90      REAL,
            doors_total        INTEGER,
            doors_wasted       INTEGER,
            clicks_in_door     INTEGER,
            prephase_peak_cps  REAL,            -- tension tien-pha (peak hand cps)
            n_bullets          INTEGER,         -- = 'n' JSON (so click/vien trong pha; = len(per_bullet))
            pre_aimed          INTEGER,         -- 0/1
            reaction_ms        REAL,
            track_obs          INTEGER,         -- so frame track quan-sat (chat luong duong tam)
            track_interp_pct   REAL,
            track_derive_pct   REAL,
            offset_flag        TEXT,            -- OK / UNRELIABLE (sync — doc-chieu khi UNRELIABLE)
            def_sig            TEXT,
            src_json           TEXT,            -- duong metrics.json nguon
            ingested_at        TEXT,
            PRIMARY KEY (tape, pha)
        );
        CREATE INDEX IF NOT EXISTS ix_phv4_defsig ON phases_v4(def_sig);
        CREATE INDEX IF NOT EXISTS ix_phv4_tape   ON phases_v4(tape);
        """
    )
    # ── MIGRATE additive: cột mới thêm sau (DB cũ) — ALTER ADD COLUMN, hàng cũ NULL. Idempotent. ──
    _add_col(c, "runs", "settled_fire_k", "INTEGER")
    _add_col(c, "runs", "settled_fire_n", "INTEGER")
    _add_col(c, "runs", "settled_variant", "TEXT")
    _add_col(c, "runs", "fsk_k", "INTEGER")
    _add_col(c, "runs", "fsk_n", "INTEGER")
    _add_col(c, "openers", "pose_ok", "INTEGER")
    # W-B 07-06 (PENDING h): hold_ms join tu audio/bullets.csv; kills.matched cho per-kill window-match
    _add_col(c, "shots", "hold_ms", "REAL")
    _add_col(c, "openers", "hold_ms", "REAL")
    _add_col(c, "kills", "matched", "INTEGER")
    conn.commit()


def _add_col(c, table, col, decl):
    """ALTER TABLE ADD COLUMN nếu chưa có (SQLite không có IF NOT EXISTS cho cột). Hàng cũ = NULL."""
    existing = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
    if col not in existing:
        c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")

# ── phases_v4 (dossier-v4 per-pha, PHIEU VANG #5 — 07-09) ──
# SO THO per-pha tu DOSSIER4_*_metrics.json. LUAT TROI #5 (Phat 07-09): CHI SO THO, CAM MOI COT
# NHAN CHAN DOAN (signature/benh/pn02/TM12...) — nhan suy dien TINH LAI TUOI moi buoi phan tich,
# KHONG dong bang vao kho. Bang RIENG, KHONG dung 6 bang DM tren.
# ⚠ TEN 'phases_v4' (KHONG 'phases'): bang 'phases' DA TON TAI (duel_classify) — dung ten do se
#   dung bang cu. Spec goi 'phases' nhung rang-buoc "KHONG dung bang cu" thang -> ten moi.
PHASE_V4_COLS = [
    "tape", "pha", "v0", "outcome", "died", "trade", "ctx", "confirm_ms", "flick_ms",
    "overshoot_px", "micro_n", "on_head_pct", "on_body_pct", "enemy_spd_p50", "enemy_spd_p90",
    "doors_total", "doors_wasted", "clicks_in_door", "prephase_peak_cps", "n_bullets",
    "pre_aimed", "reaction_ms", "track_obs", "track_interp_pct", "track_derive_pct",
    "offset_flag", "def_sig", "src_json", "ingested_at",
]

# Cot lab_runs theo thu-tu — dung chung cho REPLACE INTO va validate --json.
LAB_COLS = [
    "run_key", "date", "task", "task_id", "play_id", "def_sig", "score", "shots", "hits", "acc",
    "settled_engine_pct", "speed_at_fire_med", "dx_at_fire_med", "fire_while_moving_pct", "family",
    "over_native", "under_native", "perfect_native", "isi_p50", "hold_p50", "hold_ge_cycle_pct",
    "src", "ingested_at",
]
# Cot % (proportion-ish) cho pool-lab: in mean + min/max.
LAB_PCT_COLS = {"acc", "settled_engine_pct", "fire_while_moving_pct",
                "over_native", "under_native", "perfect_native", "hold_ge_cycle_pct"}


def _lab_upsert(conn, rows):
    """REPLACE INTO lab_runs tu list dict (key = cot LAB_COLS). Idempotent theo run_key."""
    ph = ",".join("?" * len(LAB_COLS))
    conn.executemany(
        f"REPLACE INTO lab_runs({','.join(LAB_COLS)}) VALUES({ph})",
        [tuple(r.get(c) for c in LAB_COLS) for r in rows],
    )
    conn.commit()


# ─────────────────────────── parsers ───────────────────────────
def parse_yolo(path):
    """yolo.csv per-shot -> {shot_idx, t_mouse, t_video, flag, conf, dx_px, dx_head_px}."""
    out = {}
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            idx = _fint(r.get("shot"))
            if idx is None:
                continue
            out[idx] = {
                "shot_idx": idx,
                "t_mouse": _fnum(r.get("t_mouse")),
                "t_video": _fnum(r.get("t_video")),
                "flag": _sstr(r.get("flag")),
                "conf": _fnum(r.get("conf")),
                "dx_px": _fnum(r.get("dx_px")),
                "dx_head_px": _fnum(r.get("dx_head_px")),
            }
    return out


def parse_shot_labels(path):
    """shot_classifier.json labels -> list theo thu-tu (label + dead_src per-shot)."""
    if not os.path.exists(path):
        return []
    d = json.load(open(path, encoding="utf-8"))
    return d.get("labels", [])


def parse_ftf(path):
    """ftf.csv per-opener -> list dict."""
    out = []
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            out.append(
                {
                    "opener_idx": _fint(r.get("opener")),
                    "t_video": _fnum(r.get("t_video")),
                    "nclick": _fint(r.get("nclick")),
                    "placement": _sstr(r.get("placement")),
                    "shape": _sstr(r.get("shape")),
                    "flag": _sstr(r.get("flag")),
                    "cbc_2src": _fbool(r.get("cbc_2src")),
                    "still_moving": _fbool(r.get("still_moving")),
                    "pose_ok": _fbool(r.get("pose_ok")),
                }
            )
    return out


def parse_fire_consistency(path):
    """fire_consistency.json -> (k, n, variant) HOAC (None, None, None) neu thieu.
    k = settled_fire (opener tay-DA-do, mouse-native); n = n_flick (opener co timing).
    variant: 'deadgated' CHI khi json ghi 'dead_windows' = path (tool W7 chay --dead-windows);
    'dead_windows' null (W7 no-flag) HOAC vang key (json doi cu t103/104/106) -> 'legacy'.
    (KHONG dung 'dead_dropped' lam dau-hieu: W7 in dead_dropped=0 ca khi KHONG gate.)"""
    if not os.path.exists(path):
        return None, None, None
    d = json.load(open(path, encoding="utf-8"))
    k = _fint(d.get("settled_fire"))
    n = _fint(d.get("n_flick"))
    if k is None or n is None:
        return None, None, None
    variant = "deadgated" if d.get("dead_windows") else "legacy"
    return k, n, variant


def parse_guardian_json(path):
    """guardian_duel.json (--json, MOI) -> (fsk_k, fsk_n) HOAC (None, None).
    fsk = window-matched (CHUAN 07-06); n_matched = mau-so cung populace KILL/DEATH."""
    if not os.path.exists(path):
        return None, None
    d = json.load(open(path, encoding="utf-8"))
    return _fint(d.get("fsk")), _fint(d.get("n_matched"))


def parse_bullets(path):
    """audio/bullets.csv (bullet_audio) -> list (t_down_video, hold_ms) sort theo t. Vang file -> []."""
    out = []
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            t = _fnum(r.get("t_down_video"))
            if t is not None:
                out.append((t, _fnum(r.get("hold_ms"))))
    out.sort()
    return out


def _hold_lookup(bullets, tol=0.05):
    """Tra ham tv -> hold_ms cua click GAN NHAT trong ±tol (join t_video <-> t_down_video).
    Khong match -> None (NULL, khong bia)."""
    ts = [t for t, _h in bullets]

    def get(tv):
        if tv is None or not ts:
            return None
        i = bisect.bisect_left(ts, tv)
        best = None
        for j in (i - 1, i):
            if 0 <= j < len(ts) and abs(ts[j] - tv) <= tol:
                if best is None or abs(ts[j] - tv) < abs(ts[best] - tv):
                    best = j
        return None if best is None else bullets[best][1]

    return get


def parse_phases(path):
    """duel_classify.json duels[] per-pha -> list dict."""
    out = []
    if not os.path.exists(path):
        return out
    d = json.load(open(path, encoding="utf-8"))
    for i, du in enumerate(d.get("duels", [])):
        kill = du.get("kill")
        out.append(
            {
                "phase_idx": i,
                "n": du.get("n"),
                "dmed": _fnum(du.get("dmed")),
                "xzone": du.get("xzone"),
                "pattern": du.get("pattern"),
                "opener_cps": _fnum(du.get("opener_cps")),
                "vt": _fnum(du.get("vt")),
                "rr": _fnum(du.get("rr")),
                "rev_soft": (1 if du.get("rev_soft") else 0) if du.get("rev_soft") is not None else None,
                "kill": None if kill is None else str(kill),
            }
        )
    return out


def find_kills_file(tdir):
    """Tra path file kill-times trong tdir: uu-tien 'km', fallback 'killmark'.
    Bug P14 (QUANG t98t99 07-03): t99 ghi ten 'killmark' con ingest chi tim 'km'
    -> kills=0 IM LANG. Nhan CA HAI ten. Neu ca hai co (hiem) uu-tien 'km'."""
    for name in ("km", "killmark"):
        p = os.path.join(tdir, name)
        if os.path.exists(p):
            return p
    return os.path.join(tdir, "km")  # khong ton tai -> parse_kills tra [] (giu hanh-vi cu)


def parse_kills(path):
    """km = kill-times cach nhau boi space (giay-video)."""
    if not os.path.exists(path):
        return []
    txt = open(path, encoding="utf-8").read().strip()
    if not txt:
        return []
    vals = []
    for tok in txt.split():
        f = _fnum(tok)
        if f is not None:
            vals.append(f)
    return vals


def parse_deaths(run_dir, tape):
    """Tim death_windows.json: uu-tien DIR/<tape>/death/, fallback DIR/../death_<n>/ theo tail-so cua tape.
    Tra [[t0,t1],...]."""
    cands = []
    tdir = os.path.join(run_dir, tape)
    cands.append(os.path.join(tdir, "death", "death_windows.json"))
    # fallback: death_<n> canh run-dir, n = phan so cuoi cua tape (t74 -> 74)
    digits = "".join(ch for ch in tape if ch.isdigit())
    if digits:
        parent = os.path.dirname(os.path.abspath(run_dir))
        cands.append(os.path.join(parent, f"death_{digits}", "death_windows.json"))
        cands.append(os.path.join(os.path.abspath(run_dir), f"death_{digits}", "death_windows.json"))
    for p in cands:
        if os.path.exists(p):
            data = json.load(open(p, encoding="utf-8"))
            return [(_fnum(w[0]), _fnum(w[1])) for w in data if isinstance(w, (list, tuple)) and len(w) >= 2], p
    return [], None


# ─────────────────────────── ingest ───────────────────────────
def cmd_ingest(args):
    run_dir = args.run_dir
    tape = args.tape
    def_sig = args.def_sig
    offset = args.offset
    tdir = os.path.join(run_dir, tape)
    if not os.path.isdir(tdir):
        print(f"[ERR] khong thay thu-muc tape: {tdir}", file=sys.stderr)
        return 2

    rid = run_id_of(tape, def_sig, run_dir)

    # ── parse tat-ca nguon ──
    # fallback naming-drift (vu t105 07-06): yolo.csv vang -> yolo_dx.csv;
    # duel_classify.json vang -> file 'duel_classify' khong duoi (validate JSON truoc khi tin)
    yolo_path = os.path.join(tdir, "yolo.csv")
    if not os.path.exists(yolo_path):
        alt = os.path.join(tdir, "yolo_dx.csv")
        if os.path.exists(alt):
            print(f"[INFO] yolo.csv vang -> dung nguon thay the: {alt}")
            yolo_path = alt
    yolo = parse_yolo(yolo_path)
    labels = parse_shot_labels(os.path.join(tdir, "shot_classifier.json"))
    openers = parse_ftf(os.path.join(tdir, "ftf.csv"))
    dc_path = os.path.join(tdir, "duel_classify.json")
    if not os.path.exists(dc_path):
        alt = os.path.join(tdir, "duel_classify")
        if os.path.isfile(alt):
            try:
                with open(alt, encoding="utf-8") as fh:
                    json.load(fh)
                print(f"[INFO] duel_classify.json vang -> dung nguon thay the: {alt}")
                dc_path = alt
            except (ValueError, UnicodeDecodeError):
                print(f"[WARN] {alt} ton tai nhung khong phai JSON hop-le -> bo qua", file=sys.stderr)
    phases = parse_phases(dc_path)
    km_path = find_kills_file(tdir)
    kills = parse_kills(km_path)
    if not kills and not os.path.exists(km_path):
        print(f"[WARN] khong thay file kill-times (km/killmark) trong {tdir} -> kills=0", file=sys.stderr)
    deaths, death_path = parse_deaths(run_dir, tape)
    # settled-fire (fire_consistency mouse-native) + fsk (guardian_duel window-matched) — poolable §2.3
    sf_k, sf_n, sf_var = parse_fire_consistency(os.path.join(tdir, "fire_consistency.json"))
    fsk_k, fsk_n = parse_guardian_json(os.path.join(tdir, "guardian_duel.json"))

    # merge shot labels vao yolo theo thu-tu shot_idx (labels[] theo cung thu-tu 0..N-1)
    # shot_classifier labels = shots_raw (khop yolo rows). Gan theo index tuan-tu.
    shots = []
    label_by_idx = {}
    for j, lab in enumerate(labels):
        label_by_idx[j] = lab
    for idx in sorted(yolo.keys()):
        s = dict(yolo[idx])
        lab = label_by_idx.get(idx, {})
        s["label"] = lab.get("label")
        s["dead_src"] = lab.get("dead_src")
        shots.append(s)

    # hold_ms (W-B 07-06): join audio/bullets.csv theo t_video <-> t_down_video ±0.05s; khong match -> NULL
    bullets = parse_bullets(os.path.join(tdir, "audio", "bullets.csv"))
    hold_at = _hold_lookup(bullets)
    for s in shots:
        s["hold_ms"] = hold_at(s["t_video"])
    for o in openers:
        o["hold_ms"] = hold_at(o["t_video"])

    conn = sqlite3.connect(args.db)
    try:
        ensure_schema(conn)
        c = conn.cursor()
        # idempotent: xoa moi hang cua run_id nay (o moi bang) truoc khi ghi lai
        c.execute("DELETE FROM runs WHERE run_id=?", (rid,))
        for tbl in TABLES:
            c.execute(f"DELETE FROM {tbl} WHERE run_id=?", (rid,))

        # runs
        c.execute(
            "INSERT INTO runs(run_id,tape,def_sig,offset,run_dir,ingested_at,n_shots,n_kills,"
            "settled_fire_k,settled_fire_n,settled_variant,fsk_k,fsk_n) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (rid, tape, def_sig, offset, os.path.abspath(run_dir),
             time.strftime("%Y-%m-%dT%H:%M:%S"), len(shots), len(kills),
             sf_k, sf_n, sf_var, fsk_k, fsk_n),
        )
        # shots
        c.executemany(
            "INSERT INTO shots(run_id,tape,def_sig,shot_idx,t_mouse,t_video,flag,conf,dx_px,dx_head_px,label,dead_src,hold_ms) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(rid, tape, def_sig, s["shot_idx"], s["t_mouse"], s["t_video"], s["flag"],
              s["conf"], s["dx_px"], s["dx_head_px"], s["label"], s["dead_src"], s.get("hold_ms")) for s in shots],
        )
        # openers
        c.executemany(
            "INSERT INTO openers(run_id,tape,def_sig,opener_idx,t_video,nclick,placement,shape,flag,cbc_2src,still_moving,pose_ok,hold_ms) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(rid, tape, def_sig, o["opener_idx"], o["t_video"], o["nclick"], o["placement"],
              o["shape"], o["flag"], o["cbc_2src"], o["still_moving"], o.get("pose_ok"), o.get("hold_ms")) for o in openers],
        )
        # phases
        c.executemany(
            "INSERT INTO phases(run_id,tape,def_sig,phase_idx,n,dmed,xzone,pattern,opener_cps,vt,rr,rev_soft,kill) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(rid, tape, def_sig, p["phase_idx"], p["n"], p["dmed"], p["xzone"], p["pattern"],
              p["opener_cps"], p["vt"], p["rr"], p["rev_soft"], p["kill"]) for p in phases],
        )
        # kills — cot 'matched' de NULL: guardian_duel.json hien CHI co counts
        # (fsk/n_matched/fsk_legacy/n_kills/floating_n — xac nhan schema 07-06), KHONG co per-kill
        # matched/floating times. Co data per-kill thi moi fill (khong bia 1/0 tu counts).
        c.executemany(
            "INSERT INTO kills(run_id,tape,def_sig,kill_idx,t_video) VALUES(?,?,?,?,?)",
            [(rid, tape, def_sig, i, t) for i, t in enumerate(kills)],
        )
        # deaths
        c.executemany(
            "INSERT INTO deaths(run_id,tape,def_sig,death_idx,t0,t1) VALUES(?,?,?,?,?,?)",
            [(rid, tape, def_sig, i, w[0], w[1]) for i, w in enumerate(deaths)],
        )
        conn.commit()
    finally:
        conn.close()

    print(f"[OK] ingest tape={tape} def_sig={def_sig} run_id={rid}")
    print(f"     shots={len(shots)} openers={len(openers)} phases={len(phases)} "
          f"kills={len(kills)} deaths={len(deaths)}"
          + (f" (kills<-{os.path.basename(km_path)})" if kills else "")
          + (f" (deaths<-{death_path})" if death_path else " (deaths: KHONG thay death_windows.json)"))
    print(f"     settled_fire={sf_k}/{sf_n} ({sf_var or 'khong-co'})  fsk={fsk_k}/{fsk_n}"
          + ("" if fsk_n is not None else " (guardian_duel.json: KHONG thay — chay guardian_duel --json de pool fsk)"))
    if bullets:
        nh = sum(1 for s in shots if s.get("hold_ms") is not None)
        print(f"     hold_ms<-audio/bullets.csv: {nh}/{len(shots)} shots match (join ±0.05s)")
    # guard A2 (vu t105): shots=0 ma openers/kills co -> nghi thieu/lech-ten yolo.csv/shot_classifier
    if len(shots) == 0 and (len(openers) > 0 or len(kills) > 0):
        print(f"[WARN] shots=0 nhung openers={len(openers)} kills={len(kills)} — "
              "nghi thieu yolo.csv/shot_classifier (naming-drift?)", file=sys.stderr)
    return 0


# ─────────────────────────── stats ───────────────────────────
def cmd_stats(args):
    if not os.path.exists(args.db):
        print(f"[ERR] chua co DB: {args.db}", file=sys.stderr)
        return 2
    conn = sqlite3.connect(args.db)
    try:
        ensure_schema(conn)
        c = conn.cursor()
        tapes = [r[0] for r in c.execute("SELECT DISTINCT tape FROM runs ORDER BY tape").fetchall()]
        if not tapes:
            print("(DB rong — chua ingest run nao)")
            return 0
        header = ["table"] + tapes + ["TOTAL"]
        rows = []
        for tbl in TABLES:
            row = [tbl]
            tot = 0
            for tp in tapes:
                n = c.execute(f"SELECT COUNT(*) FROM {tbl} WHERE tape=?", (tp,)).fetchone()[0]
                row.append(str(n))
                tot += n
            row.append(str(tot))
            rows.append(row)
        _print_table(header, rows)
        print()
        # them: runs metadata
        print("runs:")
        rr = c.execute("SELECT tape,def_sig,offset,n_shots,n_kills,ingested_at FROM runs ORDER BY tape").fetchall()
        _print_table(["tape", "def_sig", "offset", "n_shots", "n_kills", "ingested_at"],
                     [[str(x) for x in r] for r in rr])
    finally:
        conn.close()
    return 0


# ─────────────────────────── query ───────────────────────────
def cmd_query(args):
    if not os.path.exists(args.db):
        print(f"[ERR] chua co DB: {args.db}", file=sys.stderr)
        return 2
    sql = args.sql.strip()
    low = sql.lower()
    # doc-only guard: chan cau lam-thay-doi
    for bad in ("insert", "update", "delete", "drop", "alter", "create", "replace", "attach"):
        if low.startswith(bad) or f" {bad} " in low:
            print(f"[ERR] query chi doc-only (chan '{bad}'). Dung ingest de ghi.", file=sys.stderr)
            return 2
    conn = sqlite3.connect(args.db)
    try:
        ensure_schema(conn)
        c = conn.cursor()
        c.execute(sql)
        cols = [d[0] for d in c.description] if c.description else []
        rows = c.fetchall()
        if not cols:
            print("(khong co ket-qua)")
            return 0
        _print_table(cols, [[("" if v is None else str(v)) for v in r] for r in rows])
        print(f"\n({len(rows)} hang)")
    except sqlite3.Error as e:
        print(f"[ERR] SQL loi: {e}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    return 0


def _print_table(header, rows):
    widths = [len(h) for h in header]
    for r in rows:
        for i, cell in enumerate(r):
            widths[i] = max(widths[i], len(cell))
    line = " | ".join(h.ljust(widths[i]) for i, h in enumerate(header))
    print(line)
    print("-+-".join("-" * widths[i] for i in range(len(header))))
    for r in rows:
        print(" | ".join(r[i].ljust(widths[i]) for i in range(len(r))))


# ─────────────────────────── pool ───────────────────────────
# WHERE nguoi-dung nhap -> chi ap khi query SQL: chan tu-khoa lam-thay-doi (giong query guard).
def _safe_where(where):
    if not where:
        return ""
    low = where.lower()
    for bad in ("insert", "update", "delete", "drop", "alter", "create", "replace", "attach", ";", "--"):
        if bad in low:
            raise ValueError(f"--where chan token '{bad.strip()}' (chi cho dieu-kien doc-only)")
    return where


def _pool_opener(conn, metric, where):
    """Metric opener-based: tra list (tape, k, n, variant) theo tape (thu-tu tape).

    DENOM-SWITCH (§4 canon on-head, Phat 07-06 — chot canon=(a) ftf pose-ok):
      - Tape co du-lieu pose_ok (>=1 opener pose_ok NON-NULL) -> denom = `pose_ok=1`
        (variant='pose_ok') = loai dung opener pose-suspect crouch/nhay/ragdoll (pose_ok=0)
        MA flag-only denom cu bo sot. Khop tinh-than assessable cua flick_target_fuse.
      - Tape TOAN NULL (ingest truoc W14) -> denom = `flag IN ('ok','low_coverage')`
        (variant='legacy-flag') = hanh-vi cu. KHONG am tham tron 2 mau-so.
    Pool line in RO variant per-tape; 2 variant khac mau-so -> pool trong 1 def-sig thuong dong-nhat
    variant (0702-era usable==pose_ok gan khop; chi lech multi_at_shot/pose-suspect nho).
    ⚠ Store openers KHONG co dead-window gate -> con-so nay = on-head NON-dead-gated; canon dead-gated
      (a) song trong ftf.json block `dead_gated` (khac mau-so vai opener) — dung so thang muc, doc CHIEU.
    """
    # numerator predicate per metric
    if metric == "cbc_2src":
        num = "cbc_2src=1"
    elif metric == "settled_low":
        num = "placement IN ('chest','off') AND still_moving=0"
    elif metric == "opener_on_head":
        num = "placement='head'"
    else:
        raise ValueError(f"metric opener khong biet: {metric}")
    wc = _safe_where(where)
    and_wc = f" AND ({wc})" if wc else ""
    out = []
    tapes = [r[0] for r in conn.execute("SELECT DISTINCT tape FROM openers ORDER BY tape").fetchall()]
    for tp in tapes:
        # co du-lieu pose_ok? (>=1 opener pose_ok NON-NULL trong tape) -> chon denom
        has_pose = conn.execute(
            "SELECT COUNT(*) FROM openers WHERE tape=? AND pose_ok IS NOT NULL", (tp,)).fetchone()[0]
        if has_pose:
            denom_where = "pose_ok=1"
            variant = "pose_ok"
        else:
            denom_where = "flag IN ('ok','low_coverage')"
            variant = "legacy-flag"
        full_where = denom_where + and_wc
        n = conn.execute(f"SELECT COUNT(*) FROM openers WHERE tape=? AND {full_where}", (tp,)).fetchone()[0]
        k = conn.execute(f"SELECT COUNT(*) FROM openers WHERE tape=? AND {full_where} AND ({num})", (tp,)).fetchone()[0]
        if n > 0:
            out.append((tp, k, n, variant))
    return out


def _pool_death(conn, metric, where):
    """Metric death-based (trade / re_death): tra list (tape, k, n).
    Denominator = tong death cua tape. Numerator dung kills + deaths per-tape (python-side window logic).
    --where ap len bang deaths (vd \"tape='t73'\") — filter tape truoc khi dem.
    """
    wc = _safe_where(where)
    # tapes: neu where co, van duyet moi tape roi loc bang WHERE tren deaths
    tapes = [r[0] for r in conn.execute("SELECT DISTINCT tape FROM deaths ORDER BY tape").fetchall()]
    out = []
    for tp in tapes:
        dsql = "SELECT t0,t1 FROM deaths WHERE tape=?" + (f" AND ({wc})" if wc else "") + " ORDER BY t0"
        deaths = conn.execute(dsql, (tp,)).fetchall()
        if not deaths:
            continue
        kills = [r[0] for r in conn.execute("SELECT t_video FROM kills WHERE tape=? ORDER BY t_video", (tp,)).fetchall()]
        n = len(deaths)
        if metric == "trade":
            k = sum(1 for (t0, t1) in deaths
                    if t0 is not None and any(kt is not None and t0 - TRADE_WINDOW_S <= kt <= t0 for kt in kills))
        elif metric == "re_death":
            k = 0
            prev_t1 = None
            for (t0, t1) in deaths:
                if prev_t1 is not None and t0 is not None and t0 < prev_t1 + REDEATH_WINDOW_S:
                    k += 1
                prev_t1 = t1
        else:
            raise ValueError(f"metric death khong biet: {metric}")
        out.append((tp, k, n))
    return out


def _pool_run(conn, metric, where):
    """Metric run-based (settled_fire / fsk): tra list (tape, k, n) doc THANG tu bang runs.
    k/n = con-so may-in luc ingest (fire_consistency / guardian_duel.json) — KHONG tinh lai.
    Bo qua run k/n NULL (thieu nguon). --where ap len bang runs (vd \"settled_variant='legacy'\").
    """
    kcol, ncol = {"settled_fire": ("settled_fire_k", "settled_fire_n"),
                  "fsk": ("fsk_k", "fsk_n")}[metric]
    wc = _safe_where(where)
    base = f"{ncol} IS NOT NULL AND {ncol} > 0"
    full = base + (f" AND ({wc})" if wc else "")
    out = []
    for tp, k, n in conn.execute(
            f"SELECT tape,{kcol},{ncol} FROM runs WHERE {full} ORDER BY tape"):
        out.append((tp, int(k or 0), int(n)))
    return out


def cmd_pool(args):
    if not os.path.exists(args.db):
        print(f"[ERR] chua co DB: {args.db}", file=sys.stderr)
        return 2
    metric = args.metric
    if metric not in POOL_METRICS:
        print(f"[ERR] metric khong biet: {metric}. Chon: {', '.join(POOL_METRICS)}", file=sys.stderr)
        return 2
    spec = POOL_METRICS[metric]
    conn = sqlite3.connect(args.db)
    try:
        ensure_schema(conn)
        if spec["kind"] == "na":
            print(f"═══ POOL metric={metric} ═══")
            print(f"  {spec['desc']}")
            print("  KHONG du du-lieu trong store — khong xuat k/n (chong bia).")
            return 0
        try:
            if spec["kind"] == "opener":
                per = _pool_opener(conn, metric, args.where)
            elif spec["kind"] == "run":
                per = _pool_run(conn, metric, args.where)
            else:
                per = _pool_death(conn, metric, args.where)
        except ValueError as e:
            print(f"[ERR] {e}", file=sys.stderr)
            return 2
    finally:
        conn.close()

    print(f"═══ POOL metric={metric} ═══")
    print(f"  {spec['desc']}")
    if args.where:
        print(f"  --where: {args.where}")
    if not per:
        print("  (khong co tape nao co du-lieu sau filter)")
        return 0
    # opener metric tra (tp,k,n,variant); death/run tra (tp,k,n) — chuan-hoa ve 4-tuple.
    per = [(row[0], row[1], row[2], row[3] if len(row) > 3 else None) for row in per]
    has_variant = any(v is not None for (_t, _k, _n, v) in per)
    variants = {v for (_t, _k, _n, v) in per if v is not None}
    if len(variants) > 1:
        print(f"  ⚠ TRON 2 mau-so denom trong 1 pool: {sorted(variants)} — 2 variant KHAC mau-so, "
              "TONG gop doc CHIEU (xem cot variant + POOL-PASTE tach duoi).")
    # bang per-tape
    header = ["tape", "k", "n", "k/n", "%"] + (["denom"] if has_variant else [])
    rows = []
    K = N = 0
    for (tp, k, n, v) in per:
        pct = f"{100.0*k/n:.1f}" if n else "n/a"
        row = [tp, str(k), str(n), f"{k}/{n}", pct]
        if has_variant:
            row.append(v or "-")
        rows.append(row)
        K += k
        N += n
    _print_table(header, rows)
    # chuoi SAN-DAN cho aim-power pool: "k1/n1 k2/n2 ..."
    paste = " ".join(f"{k}/{n}" for (_tp, k, n, _v) in per)
    print()
    print(f"  POOL-PASTE (dan thang vao aim-power pool): {paste}")
    print(f"  TONG gop: {K}/{N}" + (f"  ({100.0*K/N:.1f}%)" if N else ""))
    if has_variant:
        # POOL-PASTE tach theo variant (2 mau-so KHONG tron khi pool CI)
        for v in sorted(variants):
            sub = [(k, n) for (_t, k, n, vv) in per if vv == v]
            sp = " ".join(f"{k}/{n}" for (k, n) in sub)
            print(f"  POOL-PASTE[denom={v}]: {sp}")
    print("  (aim-power lo Wilson CI + pooled — tool nay chi xuat k/n, KHONG phan-xu.)")
    return 0


# ─────────────────────────── reconcile ───────────────────────────
def _reconcile_tape(conn, tape):
    """Doi-chieu 3 nguon dead cho 1 tape, per-shot.
    Nguon: (A) shot_classifier label=='DEAD'  (B) shot t_video nam trong death-window
           (C) yolo flag bat dau 'dead' (dead_loading/dead_respawn/dead_black...).
    Tra dict: counts A/B/C, ma-tran dong-y, list mismatch (shot_idx, t_video, a,b,c, flag,label)."""
    shots = conn.execute(
        "SELECT shot_idx,t_video,label,flag FROM shots WHERE tape=? ORDER BY shot_idx", (tape,)).fetchall()
    deaths = conn.execute("SELECT t0,t1 FROM deaths WHERE tape=? ORDER BY t0", (tape,)).fetchall()

    def in_dw(tv):
        if tv is None:
            return False
        return any(t0 is not None and t1 is not None and t0 <= tv <= t1 for (t0, t1) in deaths)

    cA = cB = cC = 0
    agree3 = 0        # ca 3 nguon deu THONG-BAO dead
    agree3_alive = 0  # ca 3 nguon deu THONG-BAO khong-dead
    mism = []
    for (idx, tv, label, flag) in shots:
        a = 1 if (label == "DEAD") else 0
        b = 1 if in_dw(tv) else 0
        c = 1 if (str(flag or "").lower().startswith("dead")) else 0
        cA += a
        cB += b
        cC += c
        if a == b == c == 1:
            agree3 += 1
        elif a == b == c == 0:
            agree3_alive += 1
        else:
            mism.append((idx, tv, a, b, c, flag, label))
    return {
        "n_shots": len(shots), "n_deaths": len(deaths),
        "A_label_DEAD": cA, "B_in_death_window": cB, "C_yolo_dead": cC,
        "agree3_dead": agree3, "agree3_alive": agree3_alive,
        "n_mismatch": len(mism), "mismatch": mism,
    }


def cmd_reconcile(args):
    if not os.path.exists(args.db):
        print(f"[ERR] chua co DB: {args.db}", file=sys.stderr)
        return 2
    conn = sqlite3.connect(args.db)
    try:
        ensure_schema(conn)
        if args.tape:
            tapes = [args.tape]
        else:
            tapes = [r[0] for r in conn.execute("SELECT DISTINCT tape FROM shots ORDER BY tape").fetchall()]
        if not tapes:
            print("(DB rong / khong co shots — khong reconcile duoc)")
            return 0
        results = {tp: _reconcile_tape(conn, tp) for tp in tapes}
    finally:
        conn.close()

    # ── in ra man-hinh ──
    print("═══ RECONCILE 3-nguon-dead (per-shot) ═══")
    print("  A=shot_classifier label DEAD · B=shot trong death-window · C=yolo flag dead_*")
    hdr = ["tape", "n_shots", "n_deaths", "A(label)", "B(window)", "C(yolo)", "agree3", "mismatch"]
    rows = []
    for tp in tapes:
        r = results[tp]
        rows.append([tp, str(r["n_shots"]), str(r["n_deaths"]),
                     str(r["A_label_DEAD"]), str(r["B_in_death_window"]), str(r["C_yolo_dead"]),
                     str(r["agree3_dead"]), str(r["n_mismatch"])])
    _print_table(hdr, rows)
    print()
    for tp in tapes:
        r = results[tp]
        print(f"  {tp}: A/B/C = {r['A_label_DEAD']}/{r['B_in_death_window']}/{r['C_yolo_dead']}"
              f"  (agree-dead={r['agree3_dead']} agree-alive={r['agree3_alive']} mismatch={r['n_mismatch']})")

    # ── xuat MD ──
    report_path = args.out or DEFAULT_RECON_REPORT
    _write_reconcile_md(report_path, tapes, results)
    print(f"\n[OK] reconcile report -> {report_path}")
    return 0


def _write_reconcile_md(path, tapes, results):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    lines = []
    lines.append("# RECONCILE report — 3-nguon-dead per-shot (audit tu-dong PENDING#3)")
    lines.append("")
    lines.append(f"_Sinh boi `aim_store.py reconcile` @ {time.strftime('%Y-%m-%dT%H:%M:%S')}_")
    lines.append("")
    lines.append("Ba nguon danh-dau mot SHOT la 'dead' (bam khi dang chet/respawn/menu):")
    lines.append("")
    lines.append("- **A = shot_classifier** `label == DEAD` (nguon: shot_classifier.json)")
    lines.append("- **B = death-window** shot `t_video` nam trong `[t0,t1]` mot death (nguon: death_windows.json / death_screen.py)")
    lines.append("- **C = yolo** `flag` bat dau `dead` (dead_loading / dead_respawn / dead_black — nguon: yolo_dx.py)")
    lines.append("")
    lines.append("Neu 3 nguon KHONG khop -> dead-gate under/over-remove -> metric aim co the phong/hut. "
                 "Bang duoi = audit tu-dong; mismatch = can mat Phat soi (KHONG tu phan-xu o day).")
    lines.append("")
    lines.append("## Tong-hop per-tape")
    lines.append("")
    lines.append("| tape | n_shots | n_deaths | A label_DEAD | B in_window | C yolo_dead | agree3-dead | agree3-alive | mismatch |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for tp in tapes:
        r = results[tp]
        lines.append(f"| {tp} | {r['n_shots']} | {r['n_deaths']} | {r['A_label_DEAD']} | "
                     f"{r['B_in_death_window']} | {r['C_yolo_dead']} | {r['agree3_dead']} | "
                     f"{r['agree3_alive']} | {r['n_mismatch']} |")
    lines.append("")
    # mismatch detail per tape
    for tp in tapes:
        r = results[tp]
        lines.append(f"## {tp} — mismatch chi-tiet ({r['n_mismatch']} shot)")
        lines.append("")
        if not r["mismatch"]:
            lines.append("_(khong co mismatch — 3 nguon dong-y het)_")
            lines.append("")
            continue
        lines.append("| shot_idx | t_video | A(label) | B(window) | C(yolo) | yolo_flag | shot_label |")
        lines.append("|---|---|---|---|---|---|---|")
        for (idx, tv, a, b, c, flag, label) in r["mismatch"]:
            tvs = "" if tv is None else f"{tv:.2f}"
            lines.append(f"| {idx} | {tvs} | {a} | {b} | {c} | {flag or ''} | {label or ''} |")
        lines.append("")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


# ─────────────────────────── lab (AimLab) ───────────────────────────
def _read_csv_by_id(path):
    """Doc csv lab-curve -> dict {id: row-dict}. id = cot dau (play_key). Rong -> {}."""
    out = {}
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            k = _sstr(r.get("id"))
            if k:
                out[k] = r
    return out


def cmd_ingest_lab(args):
    """Backfill lab_runs tu lab_curve.csv (+shot60_curve.csv +track_curve.csv), HOAC 1 row tu --json.

    MAPPING (doc-header thuc-te 2026-07-05):
      lab_curve.csv  (def_sig avro-daily-v1)  = MASTER, 1 hang/run:
        id->run_key(fallback), file->play_id, mtime_iso->date, scenario->task+family,
        family->family, score_final->score, n_shots->shots, n_hits->hits,
        native_accuracy->acc, fire_while_moving_pct->fire_while_moving_pct.
      shot60_curve.csv (def_sig avro-shot60-v1) JOIN theo id (100% cua click-run):
        settled_fire_engine_pct->settled_engine_pct, speed_at_fire_median_dps->speed_at_fire_med,
        dx_at_fire_hit_median_px->dx_at_fire_med.
      track_curve.csv  JOIN theo id (track-run): chi gop score (khong co settled/dx).
      run_key = play_id (cot file) — on-dinh; thieu file -> md5(task|date)[:16].
      def_sig ghi theo nguon GIAU nhat: co shot60 -> avro-shot60-v1 ; else co track -> avro-track-v1 ;
              else avro-daily-v1. src = chuoi nguon join (vd 'daily+shot60').
      over/under/perfect/isi/hold* = NULL (khong nguon nao co — khong bia).
    REPLACE INTO idempotent (chay lai khong nhan doi).
    """
    conn = sqlite3.connect(args.db)
    try:
        ensure_schema(conn)
        if args.json:
            return _ingest_lab_json(conn, args.json)
        if not args.from_curves:
            print("[ERR] can --from-curves HOAC --json <file>", file=sys.stderr)
            return 2

        base = args.curve_dir
        lab = _read_csv_by_id(os.path.join(base, "lab_curve.csv"))
        s60 = _read_csv_by_id(os.path.join(base, "shot60_curve.csv"))
        trk = _read_csv_by_id(os.path.join(base, "track_curve.csv"))
        if not lab:
            print(f"[ERR] khong doc duoc lab_curve.csv trong {base}", file=sys.stderr)
            return 2

        rows = []
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        for k, r in lab.items():
            play_id = _sstr(r.get("file"))
            task = _sstr(r.get("scenario"))
            date = _sstr(r.get("mtime_iso"))
            run_key = play_id or hashlib.md5(f"{task}|{date}".encode("utf-8")).hexdigest()[:16]
            m = {c: None for c in LAB_COLS}
            m.update({
                "run_key": run_key, "date": date, "task": task, "task_id": None,
                "play_id": play_id, "score": _fnum(r.get("score_final")),
                "shots": _fint(r.get("n_shots")), "hits": _fint(r.get("n_hits")),
                "acc": _fnum(r.get("native_accuracy")), "family": _sstr(r.get("family")),
                "fire_while_moving_pct": _fnum(r.get("fire_while_moving_pct")),
                "ingested_at": now,
            })
            srcs = ["daily"]
            if k in s60:
                s = s60[k]
                m["settled_engine_pct"] = _fnum(s.get("settled_fire_engine_pct"))
                m["speed_at_fire_med"] = _fnum(s.get("speed_at_fire_median_dps"))
                m["dx_at_fire_med"] = _fnum(s.get("dx_at_fire_hit_median_px"))
                srcs.append("shot60")
            if k in trk:
                srcs.append("track")
            # def_sig theo nguon giau nhat
            if "shot60" in srcs:
                m["def_sig"] = "avro-shot60-v1"
            elif "track" in srcs:
                m["def_sig"] = "avro-track-v1"
            else:
                m["def_sig"] = "avro-daily-v1"
            m["src"] = "+".join(srcs)
            rows.append(m)

        _lab_upsert(conn, rows)
        n_s60 = sum(1 for m in rows if "shot60" in m["src"])
        n_trk = sum(1 for m in rows if "track" in m["src"])
        print(f"[OK] ingest-lab from-curves: {len(rows)} row backfill "
              f"(joined shot60={n_s60} track={n_trk}) -> {args.db}")
        return 0
    finally:
        conn.close()


def _ingest_lab_json(conn, path):
    """Insert/replace 1 row lab_runs tu JSON dict (key=cot). Key la = loi ro-rang."""
    d = json.load(open(path, encoding="utf-8"))
    if not isinstance(d, dict):
        print("[ERR] JSON phai la 1 object {cot: gia-tri}", file=sys.stderr)
        return 2
    bad = [k for k in d if k not in LAB_COLS]
    if bad:
        print(f"[ERR] key la (khong phai cot lab_runs): {bad}\n      cot hop-le: {LAB_COLS}", file=sys.stderr)
        return 2
    if not _sstr(d.get("run_key")):
        print("[ERR] JSON thieu run_key (PK).", file=sys.stderr)
        return 2
    m = {c: None for c in LAB_COLS}
    m.update(d)
    if not m.get("ingested_at"):
        m["ingested_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    _lab_upsert(conn, [m])
    print(f"[OK] ingest-lab --json: run_key={m['run_key']} -> lab_runs")
    return 0


def cmd_pool_lab(args):
    """Pool 1 cot lab_runs. Cot %: mean + n + min/max (per-task neu --per-task)."""
    if not os.path.exists(args.db):
        print(f"[ERR] chua co DB: {args.db}", file=sys.stderr)
        return 2
    metric = args.metric
    if metric not in LAB_COLS:
        print(f"[ERR] cot khong biet: {metric}. Cot lab_runs: {', '.join(LAB_COLS)}", file=sys.stderr)
        return 2
    conn = sqlite3.connect(args.db)
    try:
        ensure_schema(conn)
        try:
            wc = _safe_where(args.where)
        except ValueError as e:
            print(f"[ERR] {e}", file=sys.stderr)
            return 2
        where_sql = f" WHERE {wc}" if wc else ""
        is_pct = metric in LAB_PCT_COLS
        print(f"═══ POOL-LAB metric={metric}{'  (%)' if is_pct else ''} ═══")
        if args.where:
            print(f"  --where: {args.where}")
        grp = "task" if args.per_task else None
        if grp:
            sql = (f"SELECT task, COUNT({metric}) n, AVG({metric}) mean, "
                   f"MIN({metric}) mn, MAX({metric}) mx FROM lab_runs{where_sql} "
                   f"GROUP BY task ORDER BY task")
        else:
            sql = (f"SELECT '(all)' task, COUNT({metric}) n, AVG({metric}) mean, "
                   f"MIN({metric}) mn, MAX({metric}) mx FROM lab_runs{where_sql}")
        res = conn.execute(sql).fetchall()
        res = [r for r in res if r[1]]  # bo task khong co gia-tri non-NULL
        if not res:
            print("  (khong co gia-tri non-NULL sau filter)")
            return 0
        header = ["task", "n", "mean", "min", "max"]
        rows = []
        for (task, n, mean, mn, mx) in res:
            f = ".1f" if is_pct else ".2f"
            rows.append([str(task), str(n),
                         format(mean, f) if mean is not None else "",
                         format(mn, f) if mn is not None else "",
                         format(mx, f) if mx is not None else ""])
        _print_table(header, rows)
        # tong gop (khi per-task)
        if grp and len(res) > 1:
            tot = conn.execute(
                f"SELECT COUNT({metric}), AVG({metric}) FROM lab_runs{where_sql}").fetchone()
            f = ".1f" if is_pct else ".2f"
            print(f"\n  TONG: n={tot[0]}  mean={format(tot[1], f) if tot[1] is not None else 'n/a'}")
    finally:
        conn.close()
    return 0


# ─────────────────────────── phases_v4 (dossier-v4) ───────────────────────────
def _phase_v4_row(x, tape, def_sig, offset_flag, src_json, now):
    """1 pha JSON (dict) -> dict cot phases_v4. Bool -> int 0/1; None giu NULL (khong bia).
    LUAT TROI #5: CHI SO THO — KHONG suy ra nhan chan doan o day."""
    def b(v):
        return None if v is None else (1 if v else 0)
    return {
        "tape": tape, "pha": x.get("pha"), "v0": x.get("v0"), "outcome": x.get("outcome"),
        "died": b(x.get("died")), "trade": b(x.get("trade")), "ctx": x.get("ctx"),
        "confirm_ms": x.get("confirm_ms"), "flick_ms": x.get("flick_ms"),
        "overshoot_px": x.get("overshoot_px"), "micro_n": x.get("micro_n"),
        "on_head_pct": x.get("on_head_pct"), "on_body_pct": x.get("on_body_pct"),
        "enemy_spd_p50": x.get("enemy_spd_p50"), "enemy_spd_p90": x.get("enemy_spd_p90"),
        "doors_total": x.get("doors_total"), "doors_wasted": x.get("doors_wasted"),
        "clicks_in_door": x.get("clicks_in_door"), "prephase_peak_cps": x.get("prephase_peak_cps"),
        "n_bullets": x.get("n"), "pre_aimed": b(x.get("pre_aimed")), "reaction_ms": x.get("reaction_ms"),
        "track_obs": x.get("track_obs"), "track_interp_pct": x.get("track_interp_pct"),
        "track_derive_pct": x.get("track_derive_pct"), "offset_flag": offset_flag,
        "def_sig": def_sig, "src_json": src_json, "ingested_at": now,
    }


def _is_win(outcome):
    """Win = outcome co 'THẮNG' (THẮNG-KILL). no-kill / THUA-CHẾT = khong-win."""
    return 1 if (outcome and "THẮNG" in outcome) else 0


def cmd_ingest_phases(args):
    """Ingest 1 DOSSIER4_*_metrics.json -> phases_v4. IDEMPOTENT: xoa moi hang cua tape roi ghi lai
    (re-ingest cung tape = replace; xu-ly ca khi so pha giam so voi lan truoc)."""
    if not os.path.exists(args.metrics):
        print(f"[ERR] khong thay metrics json: {args.metrics}", file=sys.stderr)
        return 2
    d = json.load(open(args.metrics, encoding="utf-8"))
    prov = d.get("provenance", {})
    phases = d.get("phases", [])
    if not phases:
        print("[ERR] metrics JSON khong co phases[] (khong phai DOSSIER4 metrics?)", file=sys.stderr)
        return 2
    prov_tape = prov.get("tape")
    if prov_tape and prov_tape != args.tape:
        print(f"[WARN] --tape {args.tape} != provenance.tape {prov_tape} (van ghi theo --tape)", file=sys.stderr)
    # offset_flag: arg neu co, else provenance (JSON da mang san). Chan khi thieu ca hai.
    offset_flag = args.offset_flag or prov.get("offset_flag")
    if offset_flag not in ("OK", "UNRELIABLE"):
        print(f"[ERR] offset_flag phai OK|UNRELIABLE (arg={args.offset_flag} prov={prov.get('offset_flag')})", file=sys.stderr)
        return 2
    src_json = os.path.abspath(args.metrics)
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    rows = [_phase_v4_row(x, args.tape, args.def_sig, offset_flag, src_json, now) for x in phases]

    conn = sqlite3.connect(args.db)
    try:
        ensure_schema(conn)
        c = conn.cursor()
        c.execute("DELETE FROM phases_v4 WHERE tape=?", (args.tape,))
        ph = ",".join("?" * len(PHASE_V4_COLS))
        c.executemany(
            f"INSERT INTO phases_v4({','.join(PHASE_V4_COLS)}) VALUES({ph})",
            [tuple(r[col] for col in PHASE_V4_COLS) for r in rows],
        )
        conn.commit()
    finally:
        conn.close()

    nwin = sum(_is_win(r["outcome"]) for r in rows)
    ndied = sum(1 for r in rows if r["died"] == 1)
    print(f"[OK] ingest-phases tape={args.tape} def_sig={args.def_sig} offset_flag={offset_flag}")
    print(f"     {len(rows)} pha -> phases_v4 (win={nwin} died={ndied})  <- {os.path.basename(src_json)}")
    if offset_flag == "UNRELIABLE":
        print("     ⚠ offset UNRELIABLE — so frame-tai-click (confirm_ms/on_head/dxH...) doc-CHIEU (CANON §C)")
    return 0


def cmd_pool_phases(args):
    """In bang gop phases_v4 (loc --where) + footer win-rate per (def_sig, tape).
    Win-rate KHONG tron def_sig (vandal/sheriff mau-so khac — footer tach theo def_sig).
    Muon chieu cot rieng/tinh tay -> dung `query --sql`."""
    if not os.path.exists(args.db):
        print(f"[ERR] chua co DB: {args.db}", file=sys.stderr)
        return 2
    conn = sqlite3.connect(args.db)
    try:
        ensure_schema(conn)
        try:
            wc = _safe_where(args.where)
        except ValueError as e:
            print(f"[ERR] {e}", file=sys.stderr)
            return 2
        sql = "SELECT " + ",".join(PHASE_V4_COLS) + " FROM phases_v4"
        if wc:
            sql += f" WHERE {wc}"
        sql += " ORDER BY def_sig, tape, pha"
        cur = conn.execute(sql)
        cols = [dd[0] for dd in cur.description]
        data = cur.fetchall()
    finally:
        conn.close()

    print("═══ POOL-PHASES (phases_v4) ═══")
    if args.where:
        print(f"  --where: {args.where}")
    if not data:
        print("  (khong co pha nao sau filter)")
        return 0
    _print_table(cols, [[("" if v is None else str(v)) for v in r] for r in data])
    print(f"\n  ({len(data)} pha)")

    # footer: win-rate per (def_sig, tape) — CAM tron def_sig
    idef = cols.index("def_sig")
    itape = cols.index("tape")
    iout = cols.index("outcome")
    from collections import OrderedDict
    grp = OrderedDict()
    for r in data:
        key = (r[idef], r[itape])
        g = grp.setdefault(key, [0, 0])
        g[0] += 1
        g[1] += _is_win(r[iout])
    print("\n  WIN-RATE per (def_sig, tape) — win = outcome co 'THẮNG', KHONG tron def_sig:")
    hdr = ["def_sig", "tape", "n", "win", "W%"]
    frows = [[ds, tp, str(n), str(w), (f"{100.0*w/n:.0f}" if n else "n/a")]
             for (ds, tp), (n, w) in grp.items()]
    _print_table(hdr, frows)
    # tong per def_sig (khong grand-total xuyen def_sig)
    perdef = OrderedDict()
    for (ds, _tp), (n, w) in grp.items():
        g = perdef.setdefault(ds, [0, 0])
        g[0] += n
        g[1] += w
    print("\n  TONG per def_sig:")
    _print_table(["def_sig", "n", "win", "W%"],
                 [[ds, str(n), str(w), (f"{100.0*w/n:.0f}" if n else "n/a")]
                  for ds, (n, w) in perdef.items()])
    return 0


# ─────────────────────────── self-test ───────────────────────────
def cmd_selftest(args):
    """SELF-TEST: tao DB tam, ingest fixture nho, kiem idempotency + counts + query. Chay THAT."""
    import tempfile
    import shutil

    tmp = tempfile.mkdtemp(prefix="aimstore_st_")
    try:
        run_dir = os.path.join(tmp, "run")
        tdir = os.path.join(run_dir, "tX")
        os.makedirs(os.path.join(tdir, "death"))
        # yolo.csv: 5 shot — dung ca cho merge-check (shot0/2) va reconcile (A/B/C).
        #   shot0: flag ok,  label COMBAT, t=-0.9 (ngoai window) -> A0 B0 C0 (alive)
        #   shot1: flag no_detection, label COMBAT, t=0.1 -> A0 B0 C0
        #   shot2: flag dead_respawn, label DEAD, t=1.9 (trong window [1.65,2.3]) -> A1 B1 C1 (agree-dead)
        #   shot3: flag dead_loading, label COMBAT, t=30.0 (NGOAI moi window) -> A0 B0 C1 = MISMATCH (yolo-only)
        #   shot4: flag ok, label DEAD, t=5.0 (trong window [4.9,5.8]) -> A1 B1 C0 = MISMATCH (yolo bo sot)
        with open(os.path.join(tdir, "yolo.csv"), "w", encoding="utf-8", newline="") as f:
            f.write("shot,t_mouse,t_video,flag,conf,dx_x,dx_y,dx_px,dx_head_px,target,box\n")
            f.write("0,0.5,-0.9,ok,0.8,1,2,42.0,27.0,head,box\n")
            f.write("1,1.5,0.1,no_detection,,,,,,null,null\n")
            f.write("2,2.5,1.9,dead_respawn,,,,,,null,null\n")
            f.write("3,30.0,30.0,dead_loading,,,,,,null,null\n")
            f.write("4,5.0,5.0,ok,0.7,0,1,10.0,8.0,chest,box\n")
        # shot_classifier.json: 5 label (khop shot0..4)
        with open(os.path.join(tdir, "shot_classifier.json"), "w", encoding="utf-8") as f:
            json.dump({"summary": {"shots_raw": 5},
                       "labels": [{"label": "COMBAT", "dead_src": ""},
                                  {"label": "COMBAT", "dead_src": ""},
                                  {"label": "DEAD", "dead_src": "manual"},
                                  {"label": "COMBAT", "dead_src": ""},
                                  {"label": "DEAD", "dead_src": "manual"}]}, f)
        # ftf.csv: 5 opener — pool fixture.
        #   op1: flag no_detection  -> KHONG usable (loai khoi denom)
        #   op2: flag ok, head, pose_ok       -> denom, opener_on_head num
        #   op3: flag ok, chest, still_moving True, cbc_2src True   -> denom, cbc_2src num
        #   op4: flag low_coverage, off, still_moving False         -> denom, settled_low num
        #   op5: flag ok, chest, still_moving False -> denom, settled_low num
        #   => denom=4 ; head 1/4 ; cbc 1/4 ; settled_low 2/4
        with open(os.path.join(tdir, "ftf.csv"), "w", encoding="utf-8", newline="") as f:
            f.write("opener,t_video,nclick,placement,shape,rel_x_shot,rel_y_shot,pose_hw,pose_ok,"
                    "box_stable,pre60_path,pre60_dy,still_moving,cbc_2src,post_move,entered_head_b4_2,"
                    "inter_counts,enemy_motion,box_size_ratio,box_drift,n_det,n_frames,mean_luma,off_audited,flag\n")
            f.write("1,5.29,1,off,unknown,,,,,,891,-2,True,True,n/a,,,n/a,,,0,3,48.7,False,no_detection\n")
            f.write("2,23.31,2,head,clean-to-head,-0.1,-0.1,3.2,True,True,702,15,False,False,n/a,,,n/a,,,3,3,119,False,ok\n")
            f.write("3,40.0,2,chest,over-then-low,0.1,0.2,3.1,True,True,300,5,True,True,n/a,,,n/a,,,3,3,110,False,ok\n")
            f.write("4,60.0,3,off,off-ended,0.4,0.1,3.0,True,True,20,1,False,False,n/a,,,n/a,,,2,3,105,False,low_coverage\n")
            f.write("5,80.0,2,chest,unknown,0.05,0.1,3.2,True,True,15,0,False,False,n/a,,,n/a,,,3,3,112,False,ok\n")
        # duel_classify.json: 2 phase
        with open(os.path.join(tdir, "duel_classify.json"), "w", encoding="utf-8") as f:
            json.dump({"duels": [
                {"n": 3, "dmed": 253, "rr": 1.0, "rev_soft": True, "xzone": "XÁM",
                 "pattern": "AMBIGUOUS", "opener_cps": 86, "inter": [256, 250], "vt": -0.8, "kill": None},
                {"n": 2, "dmed": 765, "rr": None, "rev_soft": True, "xzone": "reflick",
                 "pattern": "MONOTONIC-reflick", "opener_cps": 1383, "inter": [764], "vt": 23.3, "kill": 24.1},
            ]}, f)
        # km: 4 kill. Death[2] t0=9.5 co kill 8.0 trong [9.5-2, 9.5]=[7.5,9.5] -> trade.
        with open(os.path.join(tdir, "km"), "w", encoding="utf-8") as f:
            f.write("8.0 50.13 80.07 139.84\n")
        # death_windows.json: 3 death (them 1 de test trade + re_death).
        #   d0 [1.65,2.3]  d1 [4.9,5.8]  d2 [9.5,10.5]
        #   re_death: d1.t0=4.9 < d0.t1(2.3)+6=8.3 -> re_death ; d2.t0=9.5 < d1.t1(5.8)+6=11.8 -> re_death => 2/3
        #   trade: d2.t0=9.5 co kill 8.0 trong [7.5,9.5] -> 1/3 (d0,d1 khong co kill trong cua-so)
        with open(os.path.join(tdir, "death", "death_windows.json"), "w", encoding="utf-8") as f:
            json.dump([[1.65, 2.3], [4.9, 5.8], [9.5, 10.5]], f)
        # fire_consistency.json: settled_fire 3/10, khong dead-gate key -> variant 'legacy'
        with open(os.path.join(tdir, "fire_consistency.json"), "w", encoding="utf-8") as f:
            # mimic W7 no-flag output: dead_dropped=0 + dead_windows=null PHAI ra 'legacy' (bug da can 07-06)
            json.dump({"n_flick": 10, "n_total": 12, "settled_fire": 3,
                       "dead_dropped": 0, "dead_windows": None}, f)
        # guardian_duel.json: fsk window-matched 4/9
        with open(os.path.join(tdir, "guardian_duel.json"), "w", encoding="utf-8") as f:
            json.dump({"fsk": 4, "n_matched": 9, "fsk_legacy": 6, "n_kills": 11, "floating_n": 2}, f)
        # audio/bullets.csv: hold-join fixture (W-B 07-06):
        #   0.120 -> shot1 t=0.1 (|0.02|<=0.05) hold 150 ; 23.300 -> opener2 t=23.31 hold 200 ;
        #   30.060 vs shot3 t=30.0 (|0.06|>0.05) -> KHONG match (NULL, test bien tol)
        os.makedirs(os.path.join(tdir, "audio"))
        with open(os.path.join(tdir, "audio", "bullets.csv"), "w", encoding="utf-8", newline="") as f:
            f.write("t_down_video,hold_ms,n_bullets_audio,cycle_measured_ms,flag\n")
            f.write("0.120,150.0,1,,clean\n")
            f.write("23.300,200.0,2,102.0,clean\n")
            f.write("30.060,99.0,1,,clean\n")

        db = os.path.join(tmp, "test.sqlite")

        class A:
            pass

        a = A()
        a.run_dir, a.tape, a.def_sig, a.offset, a.db = run_dir, "tX", "test-sig", -1.392, db

        fails = []

        # ingest lan 1
        rc = cmd_ingest(a)
        if rc != 0:
            fails.append("ingest#1 rc!=0")

        conn = sqlite3.connect(db)
        counts1 = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                   for t in ["runs"] + TABLES}
        conn.close()
        expect = {"runs": 1, "shots": 5, "openers": 5, "phases": 2, "kills": 4, "deaths": 3}
        for k, v in expect.items():
            if counts1[k] != v:
                fails.append(f"count {k}: got {counts1[k]} want {v}")

        # ingest lan 2 (idempotent -> counts KHONG doi)
        cmd_ingest(a)
        conn = sqlite3.connect(db)
        counts2 = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                   for t in ["runs"] + TABLES}
        # verify merge: shot 0 co dx_head_px=27 va label COMBAT; shot 2 label DEAD
        row = conn.execute("SELECT dx_head_px,label,dead_src FROM shots WHERE shot_idx=0").fetchone()
        row2 = conn.execute("SELECT label FROM shots WHERE shot_idx=2").fetchone()
        # verify phase kill merged
        killphase = conn.execute("SELECT COUNT(*) FROM phases WHERE kill IS NOT NULL").fetchone()[0]
        # verify hold_ms join (W-B): shot1=150 ; shot3 NULL (0.06>tol) ; opener2=200 ; kills.matched toan NULL
        h1 = conn.execute("SELECT hold_ms FROM shots WHERE shot_idx=1").fetchone()[0]
        h3 = conn.execute("SELECT hold_ms FROM shots WHERE shot_idx=3").fetchone()[0]
        ho2 = conn.execute("SELECT hold_ms FROM openers WHERE opener_idx=2").fetchone()[0]
        km_notnull = conn.execute("SELECT COUNT(*) FROM kills WHERE matched IS NOT NULL").fetchone()[0]
        conn.close()
        if h1 != 150.0:
            fails.append(f"shots.hold_ms join wrong: shot1={h1} want 150.0")
        if h3 is not None:
            fails.append(f"shots.hold_ms tol wrong: shot3={h3} want NULL (0.06>0.05)")
        if ho2 != 200.0:
            fails.append(f"openers.hold_ms join wrong: opener2={ho2} want 200.0")
        if km_notnull != 0:
            fails.append(f"kills.matched phai NULL het (json chi co counts): {km_notnull} non-NULL")
        for k in expect:
            if counts2[k] != counts1[k]:
                fails.append(f"NOT idempotent {k}: {counts1[k]}->{counts2[k]}")
        if row != (27.0, "COMBAT", ""):
            fails.append(f"shot0 merge wrong: {row}")
        if row2 != ("DEAD",):
            fails.append(f"shot2 label wrong: {row2}")
        if killphase != 1:
            fails.append(f"phase kill merge wrong: {killphase}")

        # query doc-only guard
        aq = A()
        aq.db = db
        aq.sql = "DELETE FROM shots"
        if cmd_query(aq) == 0:
            fails.append("query guard failed to block DELETE")
        aq.sql = "SELECT tape, COUNT(*) n FROM shots GROUP BY tape"
        if cmd_query(aq) != 0:
            fails.append("valid SELECT failed")

        # stats runs
        ast = A()
        ast.db = db
        if cmd_stats(ast) != 0:
            fails.append("stats rc!=0")

        # ── POOL: dung so-hoc lop-loi (goi _pool_* truc-tiep de assert k/n) ──
        conn = sqlite3.connect(db)
        try:
            ensure_schema(conn)
            # opener metrics — DENOM-SWITCH (§4, W16): tape co pose_ok NON-NULL -> denom=pose_ok=1.
            #   op1 pose_ok NULL (loai) ; op2-5 pose_ok=1 -> denom=4 ; head 1(op2) ; cbc 1(op3) ; settled_low 2(op4,op5)
            #   variant='pose_ok' (4-tuple)
            p_head = _pool_opener(conn, "opener_on_head", None)
            p_cbc = _pool_opener(conn, "cbc_2src", None)
            p_slow = _pool_opener(conn, "settled_low", None)
            if p_head != [("tX", 1, 4, "pose_ok")]:
                fails.append(f"pool opener_on_head wrong: {p_head} want [('tX',1,4,'pose_ok')]")
            if p_cbc != [("tX", 1, 4, "pose_ok")]:
                fails.append(f"pool cbc_2src wrong: {p_cbc} want [('tX',1,4,'pose_ok')]")
            if p_slow != [("tX", 2, 4, "pose_ok")]:
                fails.append(f"pool settled_low wrong: {p_slow} want [('tX',2,4,'pose_ok')]")
            # --where filter tren denom pose_ok: flag='ok' (op2,op3,op5 pose_ok=1&ok) -> denom=3, settled_low=1(op5)
            p_slow_w = _pool_opener(conn, "settled_low", "flag='ok'")
            if p_slow_w != [("tX", 1, 3, "pose_ok")]:
                fails.append(f"pool settled_low --where wrong: {p_slow_w} want [('tX',1,3,'pose_ok')]")
            # DENOM-SWITCH fallback: tape TOAN pose_ok NULL -> denom=flag-usable, variant='legacy-flag'.
            #   Gia-lap: set moi pose_ok cua tX ve NULL trong 1 conn tam (KHONG dung DB that).
            import tempfile as _tf
            _dbnull = os.path.join(os.path.dirname(db), "test_null.sqlite")
            import shutil as _sh
            _sh.copy(db, _dbnull)
            cn2 = sqlite3.connect(_dbnull)
            cn2.execute("UPDATE openers SET pose_ok=NULL")
            cn2.commit()
            # legacy denom = flag IN('ok','low_coverage') = op2,op3,op4,op5 (op1 flag=no_detection loai) = 4
            #   head 1(op2) ; settled_low 2(op4 off sm0, op5 chest sm0)
            p_head_leg = _pool_opener(cn2, "opener_on_head", None)
            p_slow_leg = _pool_opener(cn2, "settled_low", None)
            if p_head_leg != [("tX", 1, 4, "legacy-flag")]:
                fails.append(f"pool opener_on_head legacy wrong: {p_head_leg} want [('tX',1,4,'legacy-flag')]")
            if p_slow_leg != [("tX", 2, 4, "legacy-flag")]:
                fails.append(f"pool settled_low legacy wrong: {p_slow_leg} want [('tX',2,4,'legacy-flag')]")
            cn2.close()
            os.remove(_dbnull)
            # death metrics: trade 1/3 ; re_death 2/3
            p_trade = _pool_death(conn, "trade", None)
            p_red = _pool_death(conn, "re_death", None)
            if p_trade != [("tX", 1, 3)]:
                fails.append(f"pool trade wrong: {p_trade} want [('tX',1,3)]")
            if p_red != [("tX", 2, 3)]:
                fails.append(f"pool re_death wrong: {p_red} want [('tX',2,3)]")
            # run metrics: settled_fire 3/10 (variant legacy) ; fsk 4/9
            p_sf = _pool_run(conn, "settled_fire", None)
            p_fsk = _pool_run(conn, "fsk", None)
            if p_sf != [("tX", 3, 10)]:
                fails.append(f"pool settled_fire wrong: {p_sf} want [('tX',3,10)]")
            if p_fsk != [("tX", 4, 9)]:
                fails.append(f"pool fsk wrong: {p_fsk} want [('tX',4,9)]")
            # --where variant filter: legacy -> giu ; deadgated -> rong
            p_sf_leg = _pool_run(conn, "settled_fire", "settled_variant='legacy'")
            p_sf_dg = _pool_run(conn, "settled_fire", "settled_variant='deadgated'")
            if p_sf_leg != [("tX", 3, 10)]:
                fails.append(f"pool settled_fire legacy wrong: {p_sf_leg} want [('tX',3,10)]")
            if p_sf_dg != []:
                fails.append(f"pool settled_fire deadgated wrong: {p_sf_dg} want []")
            # pose_ok cot: op2..op5 pose_ok=True (4) ; op1 pose_ok='' -> NULL
            n_pose = conn.execute("SELECT COUNT(*) FROM openers WHERE tape='tX' AND pose_ok=1").fetchone()[0]
            n_null = conn.execute("SELECT COUNT(*) FROM openers WHERE tape='tX' AND pose_ok IS NULL").fetchone()[0]
            if n_pose != 4:
                fails.append(f"pose_ok=1 count wrong: {n_pose} want 4")
            if n_null != 1:
                fails.append(f"pose_ok NULL count wrong: {n_null} want 1")
            # reconcile: A(label_DEAD)=2 shot2+shot4 ; B(window)=2 shot2+shot4 ; C(yolo)=2 shot2+shot3
            #   mismatch: shot3 (0,0,1) + shot4 (1,1,0) = 2 ; agree-dead=1 (shot2) ; agree-alive=1 (shot0,shot1) -> 2
            rc_res = _reconcile_tape(conn, "tX")
            if (rc_res["A_label_DEAD"], rc_res["B_in_death_window"], rc_res["C_yolo_dead"]) != (2, 2, 2):
                fails.append(f"reconcile A/B/C wrong: {rc_res['A_label_DEAD']}/{rc_res['B_in_death_window']}/{rc_res['C_yolo_dead']} want 2/2/2")
            if rc_res["n_mismatch"] != 2:
                fails.append(f"reconcile mismatch wrong: {rc_res['n_mismatch']} want 2")
            if rc_res["agree3_dead"] != 1:
                fails.append(f"reconcile agree3_dead wrong: {rc_res['agree3_dead']} want 1")
            if rc_res["agree3_alive"] != 2:
                fails.append(f"reconcile agree3_alive wrong: {rc_res['agree3_alive']} want 2")
            mism_idx = sorted(m[0] for m in rc_res["mismatch"])
            if mism_idx != [3, 4]:
                fails.append(f"reconcile mismatch shots wrong: {mism_idx} want [3,4]")
        finally:
            conn.close()

        # POOL na-metric (one_tap): cmd_pool rc==0, in "KHONG du du-lieu", KHONG crash
        ap_na = A()
        ap_na.db, ap_na.metric, ap_na.where = db, "one_tap", None
        if cmd_pool(ap_na) != 0:
            fails.append("pool one_tap (na) rc!=0")

        # POOL --where guard: token ghi bi chan (rc!=0)
        ap_bad = A()
        ap_bad.db, ap_bad.metric, ap_bad.where = db, "cbc_2src", "1=1; DROP TABLE openers"
        if cmd_pool(ap_bad) == 0:
            fails.append("pool --where guard failed to block DROP")

        # cmd_pool full path (opener + death + run) rc==0
        for m in ("cbc_2src", "settled_low", "opener_on_head", "trade", "re_death", "settled_fire", "fsk"):
            ap = A()
            ap.db, ap.metric, ap.where = db, m, None
            if cmd_pool(ap) != 0:
                fails.append(f"cmd_pool {m} rc!=0")

        # RECONCILE full path: rc==0 + report MD sinh ra + co bang mismatch
        rep = os.path.join(tmp, "recon.md")
        arc = A()
        arc.db, arc.tape, arc.out = db, None, rep
        if cmd_reconcile(arc) != 0:
            fails.append("cmd_reconcile rc!=0")
        if not os.path.exists(rep):
            fails.append("reconcile report MD khong sinh ra")
        else:
            txt = open(rep, encoding="utf-8").read()
            if "mismatch chi-tiet" not in txt or "| 3 |" not in txt:
                fails.append("reconcile MD thieu bang mismatch (shot 3)")

        # ── fallback naming-drift (W-B): tY co yolo_dx.csv + duel_classify (khong duoi) ──
        tdirY = os.path.join(run_dir, "tY")
        os.makedirs(tdirY)
        with open(os.path.join(tdirY, "yolo_dx.csv"), "w", encoding="utf-8", newline="") as f:
            f.write("shot,t_mouse,t_video,flag,conf,dx_px,dx_head_px\n")
            f.write("0,1.0,1.0,ok,0.9,5.0,3.0\n")
        with open(os.path.join(tdirY, "duel_classify"), "w", encoding="utf-8") as f:
            json.dump({"duels": [{"n": 2, "dmed": 100, "kill": None}]}, f)
        aY = A()
        aY.run_dir, aY.tape, aY.def_sig, aY.offset, aY.db = run_dir, "tY", "test-sig", 0.0, db
        if cmd_ingest(aY) != 0:
            fails.append("ingest tY (fallback) rc!=0")
        conn = sqlite3.connect(db)
        nY = conn.execute("SELECT COUNT(*) FROM shots WHERE tape='tY'").fetchone()[0]
        pY = conn.execute("SELECT COUNT(*) FROM phases WHERE tape='tY'").fetchone()[0]
        conn.close()
        if nY != 1:
            fails.append(f"fallback yolo_dx.csv khong an: shots tY={nY} want 1")
        if pY != 1:
            fails.append(f"fallback duel_classify khong an: phases tY={pY} want 1")

        # ── guard shots=0 (W-B): tZ chi co km -> WARN shots=0 nhung kills>0 ──
        import io
        import contextlib
        tdirZ = os.path.join(run_dir, "tZ")
        os.makedirs(tdirZ)
        with open(os.path.join(tdirZ, "km"), "w", encoding="utf-8") as f:
            f.write("1.0 2.0\n")
        aZ = A()
        aZ.run_dir, aZ.tape, aZ.def_sig, aZ.offset, aZ.db = run_dir, "tZ", "test-sig", 0.0, db
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rcZ = cmd_ingest(aZ)
        if rcZ != 0:
            fails.append("ingest tZ (guard) rc!=0")
        if "shots=0" not in err.getvalue():
            fails.append("guard shots=0 khong in [WARN]")

        # ── phases_v4 (PHIEU VANG #5): ingest-phases idempotent + bool->int + NULL passthrough ──
        mpath = os.path.join(tmp, "DOSSIER4_tP_metrics.json")
        with open(mpath, "w", encoding="utf-8") as f:
            json.dump({
                "provenance": {"tape": "tP", "offset_flag": "OK"},
                "phases": [
                    # d01 win, pre_aimed True, flick_ms NULL (test None passthrough), prephase 100
                    {"pha": "d01", "v0": 1.0, "outcome": "THẮNG-KILL", "died": False, "trade": False,
                     "ctx": "nguội", "confirm_ms": -5.0, "flick_ms": None, "overshoot_px": 0.0,
                     "micro_n": 3, "on_head_pct": 40.0, "on_body_pct": 30.0, "enemy_spd_p50": 200.0,
                     "enemy_spd_p90": 500.0, "doors_total": 2, "doors_wasted": 1, "clicks_in_door": 1,
                     "prephase_peak_cps": 100.0, "n": 4, "per_bullet": [0, 0, 0, 0], "pre_aimed": True,
                     "reaction_ms": 220.0, "track_obs": 100, "track_interp_pct": 2.0, "track_derive_pct": 3.0},
                    # d02 loss, pre_aimed False, prephase 300
                    {"pha": "d02", "v0": 5.0, "outcome": "THUA-CHẾT", "died": True, "trade": True,
                     "ctx": "sau-chết", "confirm_ms": 12.0, "flick_ms": 250.0, "overshoot_px": 30.0,
                     "micro_n": 8, "on_head_pct": 5.0, "on_body_pct": 44.0, "enemy_spd_p50": 400.0,
                     "enemy_spd_p90": 900.0, "doors_total": 5, "doors_wasted": 5, "clicks_in_door": 0,
                     "prephase_peak_cps": 300.0, "n": 5, "per_bullet": [0]*5, "pre_aimed": False,
                     "reaction_ms": 300.0, "track_obs": 200, "track_interp_pct": 1.0, "track_derive_pct": 2.0},
                ]}, f, ensure_ascii=False)
        aP = A()
        aP.metrics, aP.tape, aP.def_sig, aP.offset_flag, aP.db = mpath, "tP", "sig-x", None, db
        if cmd_ingest_phases(aP) != 0:
            fails.append("ingest-phases rc!=0")
        conn = sqlite3.connect(db)
        try:
            npv = conn.execute("SELECT COUNT(*) FROM phases_v4 WHERE tape='tP'").fetchone()[0]
            if npv != 2:
                fails.append(f"phases_v4 count wrong: {npv} want 2")
            # bool->int, NULL passthrough, offset_flag from provenance, n_bullets=n
            r1 = conn.execute("SELECT died,pre_aimed,flick_ms,offset_flag,n_bullets,outcome "
                              "FROM phases_v4 WHERE tape='tP' AND pha='d01'").fetchone()
            if r1 != (0, 1, None, "OK", 4, "THẮNG-KILL"):
                fails.append(f"phases_v4 d01 map wrong: {r1}")
            r2 = conn.execute("SELECT died,trade,pre_aimed FROM phases_v4 WHERE tape='tP' AND pha='d02'").fetchone()
            if r2 != (1, 1, 0):
                fails.append(f"phases_v4 d02 bool wrong: {r2}")
            # old 'phases' table (duel_classify) UNCHANGED by phases_v4 ingest
            nph_old = conn.execute("SELECT COUNT(*) FROM phases WHERE tape='tX'").fetchone()[0]
            if nph_old != 2:
                fails.append(f"OLD phases table changed by phases_v4: tX={nph_old} want 2")
        finally:
            conn.close()
        # idempotent replace: re-ingest with FEWER phases -> stale removed
        with open(mpath, "w", encoding="utf-8") as f:
            json.dump({"provenance": {"tape": "tP", "offset_flag": "UNRELIABLE"},
                       "phases": [{"pha": "d01", "outcome": "no-kill", "n": 1, "pre_aimed": False}]}, f, ensure_ascii=False)
        cmd_ingest_phases(aP)
        conn = sqlite3.connect(db)
        try:
            npv2 = conn.execute("SELECT COUNT(*) FROM phases_v4 WHERE tape='tP'").fetchone()[0]
            fl = conn.execute("SELECT offset_flag FROM phases_v4 WHERE tape='tP' AND pha='d01'").fetchone()[0]
            if npv2 != 1:
                fails.append(f"phases_v4 idempotent-replace wrong: {npv2} want 1 (stale d02 not removed)")
            if fl != "UNRELIABLE":
                fails.append(f"phases_v4 offset_flag re-read wrong: {fl} want UNRELIABLE")
        finally:
            conn.close()
        # pool-phases --where guard blocks write tokens; valid where rc==0
        appw = A()
        appw.db, appw.where = db, "1=1; DROP TABLE phases_v4"
        if cmd_pool_phases(appw) == 0:
            fails.append("pool-phases --where guard failed to block DROP")
        appok = A()
        appok.db, appok.where = db, "def_sig='sig-x'"
        if cmd_pool_phases(appok) != 0:
            fails.append("pool-phases valid where rc!=0")

        print()
        if fails:
            print("SELF-TEST FAILED:")
            for x in fails:
                print("  -", x)
            return 1
        print("SELF-TEST PASSED (ingest + idempotent + merge + hold_ms + fallback + guard-shots0 "
              "+ guard + stats + query + pool + reconcile + phases_v4)")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ─────────────────────────── cli ───────────────────────────
def build_parser():
    p = argparse.ArgumentParser(
        description="Kho per-shot truong-ton (SQLite stdlib) cho run DM aim.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("ingest", help="Doc 1 run/tape -> ghi vao DB (idempotent).")
    pi.add_argument("--run-dir", required=True, help="Thu-muc CHUA <tape>/ (vd D:/AIM/outputs/dm_run_0702)")
    pi.add_argument("--tape", required=True, help="Tag tape (vd t73) — la ten sub-dir trong run-dir")
    pi.add_argument("--offset", type=float, required=True, help="video = mouse + offset (s)")
    pi.add_argument("--def-sig", default=DEFAULT_DEF_SIG, help=f"chu-ky dinh-nghia-metric (mac-dinh {DEFAULT_DEF_SIG})")
    pi.add_argument("--db", default=DEFAULT_DB, help=f"duong-dan DB (mac-dinh {DEFAULT_DB})")
    pi.set_defaults(func=cmd_ingest)

    ps = sub.add_parser("stats", help="Dem moi bang theo tape.")
    ps.add_argument("--db", default=DEFAULT_DB)
    ps.set_defaults(func=cmd_stats)

    pq = sub.add_parser("query", help="Chay SQL doc-only, in bang.")
    pq.add_argument("--sql", required=True)
    pq.add_argument("--db", default=DEFAULT_DB)
    pq.set_defaults(func=cmd_query)

    pp = sub.add_parser("pool", help="Xuat per-tape k/n + chuoi san-dan cho aim-power pool.",
                        formatter_class=argparse.RawDescriptionHelpFormatter,
                        description="Metric (proportion) ho-tro:\n" +
                        "\n".join(f"  {m:<15} {POOL_METRICS[m]['desc']}" for m in POOL_METRICS))
    pp.add_argument("--metric", required=True, choices=list(POOL_METRICS),
                    help="con-neo can pool (xem list o tren)")
    pp.add_argument("--where", default=None,
                    help="dieu-kien SQL doc-only them (vd \"tape='t73'\" hoac \"nclick>=2\") — chan token ghi")
    pp.add_argument("--db", default=DEFAULT_DB)
    pp.set_defaults(func=cmd_pool)

    pr = sub.add_parser("reconcile", help="Doi-chieu 3 nguon dead per-shot -> bang mismatch + reconcile_report.md")
    pr.add_argument("--tape", default=None, help="chi 1 tape (vd t73); bo trong = moi tape")
    pr.add_argument("--out", default=None, help=f"duong MD report (mac-dinh {DEFAULT_RECON_REPORT})")
    pr.add_argument("--db", default=DEFAULT_DB)
    pr.set_defaults(func=cmd_reconcile)

    pil = sub.add_parser("ingest-lab", help="Backfill lab_runs tu lab_curve/shot60/track csv, HOAC --json 1 row.",
                         formatter_class=argparse.RawDescriptionHelpFormatter,
                         description=cmd_ingest_lab.__doc__)
    pil.add_argument("--from-curves", action="store_true", help="Backfill tu outputs/lab_curve/*.csv")
    pil.add_argument("--json", default=None, help="Insert/replace 1 row lab_runs tu JSON dict (key=cot)")
    pil.add_argument("--curve-dir", default="D:/AIM/outputs/lab_curve", help="Thu-muc chua lab_curve csv")
    pil.add_argument("--db", default=DEFAULT_DB)
    pil.set_defaults(func=cmd_ingest_lab)

    ppl = sub.add_parser("pool-lab", help="Pool 1 cot lab_runs (mean+n+min/max, --per-task).")
    ppl.add_argument("--metric", required=True, help=f"cot lab_runs; xem: {', '.join(LAB_COLS)}")
    ppl.add_argument("--where", default=None, help="dieu-kien SQL doc-only (vd \"family='click'\") — chan token ghi")
    ppl.add_argument("--per-task", action="store_true", help="nhom theo task")
    ppl.add_argument("--db", default=DEFAULT_DB)
    ppl.set_defaults(func=cmd_pool_lab)

    pip = sub.add_parser("ingest-phases", help="Ingest 1 DOSSIER4_*_metrics.json -> phases_v4 (idempotent, SO THO).",
                         formatter_class=argparse.RawDescriptionHelpFormatter,
                         description=cmd_ingest_phases.__doc__)
    pip.add_argument("--metrics", required=True, help="duong DOSSIER4_<tape>_metrics.json")
    pip.add_argument("--tape", required=True, help="Tag tape (vd t109)")
    pip.add_argument("--def-sig", required=True, help="chu-ky dinh-nghia-metric (vd dm-vandal-125hz-v1)")
    pip.add_argument("--offset-flag", default=None, choices=["OK", "UNRELIABLE"],
                     help="OK|UNRELIABLE — bo trong = doc tu provenance.offset_flag trong JSON")
    pip.add_argument("--db", default=DEFAULT_DB)
    pip.set_defaults(func=cmd_ingest_phases)

    ppp = sub.add_parser("pool-phases", help="In bang gop phases_v4 (--where) + win-rate per def_sig/tape.")
    ppp.add_argument("--where", default=None,
                     help="dieu-kien SQL doc-only (vd \"pre_aimed=1\" hoac \"def_sig='dm-vandal-125hz-v1'\") — chan token ghi")
    ppp.add_argument("--db", default=DEFAULT_DB)
    ppp.set_defaults(func=cmd_pool_phases)

    pt = sub.add_parser("selftest", help="Self-test (tao DB tam, chay that).")
    pt.set_defaults(func=cmd_selftest)

    return p


def main():
    p = build_parser()
    args = p.parse_args()
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
