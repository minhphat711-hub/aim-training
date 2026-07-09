#!/usr/bin/env python3
"""calib_ledger.py — SO-CAI dung-sai tool-vs-mat (calibration ledger). v2.

MUC DICH: ghi lai MOI lan mot con-so tool (audit_render band / ftf-band / intersect-death-window
/ ...) BAT DONG voi nhan MAT (eye-triage montage / Phat chat-duyet), roi bao ty-le bat-dong
per-tool va per-cell-type. Day la "so-cai hoc-viec" cua chinh cong doer/judge: neu mot loai tool
cu bat-dong voi mat -> tool do dang bi "junk wearing a lab coat", can siet gate/dinh-nghia.

KHONG phan-xu (verdict) ho Phat. Chi GHI (add) + DEM (report) + DOI-TRANG-THAI (resolve).
Cot 'resolved' luu KET-CUC ai dung:
  - "treo"          = chua chot, cho mat Phat.
  - "eye-thang"     = mat dung, tool sai (disagreement THUC).
  - "tool-thang"    = tool dung, doc-mat sai.
  - "ratify-YYYY-MM-DD" = Phat chat-duyet ca hai khop (agree, KHONG phai bat-dong).
  - bat ky chuoi nao khac = tu-do (vd "reconcile", "ca-hai-sai").

★ v2 — HAI MAU-SO (n_tool, n_eye): phan-biet BAT-DONG-DEM vs BAT-DONG-NHAN-CUNG-n.
  n_tool = mau-so (tong) ben TOOL dem; n_eye = mau-so ben MAT dem.
  - n_tool != n_eye  -> BAT-DONG-DEM (count-mismatch): hai ben dem tong KHAC nhau
                        (vd tool thay 12 duel, mat thay 23) -> ban-chat la sai-COUNT, chua
                        chac sai-nhan. Day la co-hoi calib mau-so truoc khi cai nhau ve nhan.
  - n_tool == n_eye (deu > 0) -> BAT-DONG-NHAN-CUNG-n (label-mismatch): dong-y tong, nhung
                        gan nhan khac -> bat-dong THUC-SU ve NHAN (tool goi head, mat goi than).
  - thieu mot/ca-hai n (rong) -> "khong-ro-n" (khong quy duoc, vd dong ratify khong co so).
  report() tach rieng ba nhom nay trong khoi disagree.

DINH-NGHIA 'bat-dong' de dem trong report:
  Mot dong TINH LA BAT-DONG (disagreement) khi resolved bat dau bang "eye-thang" hoac "tool-thang"
  hoac == "treo" (treo = NGHI bat-dong, chua go). resolved bat dau "ratify" = AGREE (khong dem
  bat-dong). Ty-le bat-dong = disagree / (agree+disagree); treo dem RIENG.

CSV: D:/AIM/store/calib_ledger.csv (mac dinh --csv doi duoc).
Cot: date,tape,cell,tool_label,eye_label,n_tool,n_eye,who,resolved,note
  date        YYYY-MM-DD
  tape        vd t73 / t74 / t75
  cell        o-so-cai buoi phan-tich, vd "§4.2" hoac "§4.1" (dinh-danh cell trong DATA_*.md)
  tool_label  nhan con-so tool + nguon, vd 'audit_render-band GAN+TRUNG on-body 10/12'
  eye_label   nhan mat, vd 'eye-triage-montage NGOAI 13/23'
  n_tool      mau-so (tong) ben tool dem (rong neu khong suy duoc)
  n_eye       mau-so (tong) ben mat dem (rong neu khong suy duoc)
  who         ai-vs-ai: 'may-vs-may' (tool doc vs eye-tool doc) / 'may-doc' (tool vs Phat) /
              'phat' (Phat chat-duyet truc-tiep)
  resolved    xem tren
  note        ghi chu tu-do (co the rong)

CACH DUNG:
  add:     ghi mot dong moi (moi truong = mot flag). --n-tool/--n-eye/--note tuy chon.
  resolve: doi trang-thai dong TREO (khong sua CSV tay). Chon dong bang --id (so thu-tu 1-based
           tinh CA header=dong-1, tuc dong du-lieu dau = 2) HOAC --match (substring khop
           tool_label/eye_label/cell/tape; phai khop DUY-NHAT 1 dong). --to eye-thang|tool-thang|
           ratify (ratify -> tu dong 'ratify-<today>'). --note-append noi-them ghi-chu.
  report:  in ty-le bat-dong per-tool-family + per-cell-type + tong + breakdown DEM-vs-NHAN.
           --json de xuat may-doc.
  seed:    ghi 4 dong that 2026-07-02 (idempotent: bo qua dong da co, so-khop date+tape+cell+tool_label).
  migrate: nang CSV cu (khong co cot n_tool/n_eye) len v2, dien n suy duoc tu tool_label/eye_label
           dang 'a/b'. Idempotent (chay lai khong hong). --dry-run chi in du-tinh.

SELF-TEST: chay `calib_ledger.py --selftest` -> tao CSV tam, add/report/seed/resolve/migrate, assert,
xoa. Zero side-effect len CSV that. PHAI xanh truoc khi tin tool.

Windows: PYTHONUTF8=1 BAT BUOC (in "§" / dau tieng-Viet). Prefix:
  $env:PYTHONUTF8=1; & "D:\\AIM\\.venv\\Scripts\\python.exe" tools\\calib_ledger.py report
"""
import argparse, csv, os, re, sys, tempfile
from collections import defaultdict
from datetime import date as _date

DEFAULT_CSV = r"D:/AIM/store/calib_ledger.csv"
COLS = ["date", "tape", "cell", "tool_label", "eye_label", "n_tool", "n_eye", "who", "resolved", "note"]
# Cot cu (v1) — dung de nhan-dien CSV chua migrate.
COLS_V1 = ["date", "tape", "cell", "tool_label", "eye_label", "who", "resolved", "note"]

# 4 dong seed THAT 2026-07-02 (tu spec viec #7). Moi tuple = gia-tri theo thu-tu COLS (v2, co n).
SEED_ROWS = [
    # (1) t73 §4.2: tool audit_render band GAN+TRUNG on-body 10/12 VS eye montage NGOAI 13/23 -> treo
    #     n_tool=12, n_eye=23 -> BAT-DONG-DEM (khac mau-so)
    ["2026-07-02", "t73", "§4.2",
     "audit_render-band GAN+TRUNG on-body 10/12",
     "eye-triage-montage NGOAI 13/23",
     "12", "23",
     "may-vs-may", "treo",
     "band vs montage khac mau-so; chua go, cho mat Phat"],
    # (2) t75 §4.2: tool ftf-band head 8/17 VS eye montage dau 0/24 -> treo
    #     n_tool=17, n_eye=24 -> BAT-DONG-DEM (khac mau-so)
    ["2026-07-02", "t75", "§4.2",
     "ftf-band head 8/17",
     "eye-triage-montage dau 0/24",
     "17", "24",
     "may-vs-may", "treo",
     "ftf head-frac vs mat dem dau; lech lon, cho mat Phat"],
    # (3) t73 §4.1: tool intersect-death-window nghi FP killer-POV 3 kill VS eye ALIVE ca 3 kill that -> eye-thang
    #     n_tool=3, n_eye=3 -> BAT-DONG-NHAN-CUNG-n (dong-y 3, khac nhan alive/dead)
    ["2026-07-02", "t73", "§4.1",
     "intersect-death-window nghi FP killer-POV 3 kill",
     "eye-triage ALIVE ca 3, kill that",
     "3", "3",
     "may-doc", "eye-thang",
     "mat xac nhan ALIVE ca 3; tool death-window FP -> eye thang"],
    # (4) t74/t75 §4: Phat chat-duyet 'ok het' -> ratify (khong co mau-so -> n rong)
    ["2026-07-02", "t74/t75", "§4",
     "DATA §4 (t74+t75) full",
     "Phat chat-duyet 'ok het'",
     "", "",
     "phat", "ratify-2026-07-02",
     "Phat chat-duyet agree ca hai tape"],
]


def _read(csv_path):
    """Doc CSV, tra list-of-dict. Neu la CSV v1 (khong co n_tool/n_eye) -> dien rong cho 2 cot moi
    (khong ghi lai file; chi normalize trong-bo-nho de report/resolve chay duoc). migrate() moi ghi that."""
    if not os.path.exists(csv_path):
        return []
    with open(csv_path, "r", encoding="utf-8", newline="") as f:
        r = csv.DictReader(f)
        rows = [dict(row) for row in r]
    # normalize: bao dam moi row co du COLS keys (v1 thieu n_tool/n_eye -> "")
    for row in rows:
        for c in COLS:
            if c not in row:
                row[c] = ""
    return rows


def _is_v1_csv(csv_path):
    """True neu file ton tai va header dung dang v1 (thieu n_tool/n_eye)."""
    if not os.path.exists(csv_path):
        return False
    with open(csv_path, "r", encoding="utf-8", newline="") as f:
        first = f.readline().strip()
    hdr = [h.strip() for h in first.split(",")]
    return ("n_tool" not in hdr) and ("tool_label" in hdr)


def _write_all(csv_path, rows):
    os.makedirs(os.path.dirname(os.path.abspath(csv_path)), exist_ok=True)
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        for row in rows:
            w.writerow({c: row.get(c, "") for c in COLS})


def _append_row(csv_path, row):
    """Append mot dong; tu viet header (v2) neu file chua co."""
    exists = os.path.exists(csv_path)
    os.makedirs(os.path.dirname(os.path.abspath(csv_path)), exist_ok=True)
    with open(csv_path, "a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        if not exists:
            w.writeheader()
        w.writerow({c: row.get(c, "") for c in COLS})


def _key(row):
    """Khoa idempotent: date+tape+cell+tool_label (mot con-neo/buoi khong ghi trung)."""
    return (row.get("date", ""), row.get("tape", ""), row.get("cell", ""), row.get("tool_label", ""))


def _tool_family(tool_label):
    """Rut 'ho tool' = token dau truoc khoang-trang/gach. audit_render-band/ftf-band/intersect-... ."""
    lab = (tool_label or "").strip()
    if not lab:
        return "(rong)"
    head = lab.split()[0]
    return head


def _cell_type(cell):
    """Loai cell = phan §X.Y -> §X (gom §4.1/§4.2 ve §4). Giu nguyen neu khong khop §."""
    c = (cell or "").strip()
    if c.startswith("§"):
        body = c[1:]
        major = body.split(".")[0].split()[0] if body else ""
        return "§" + major if major else c
    return c or "(rong)"


def _classify(resolved):
    """Tra ('agree'|'disagree'|'treo'). ratify* -> agree ; eye-thang/tool-thang -> disagree ; treo -> treo ;
    khac -> disagree (bat-dong da go bang mot cach-khac)."""
    r = (resolved or "").strip().lower()
    if r.startswith("ratify"):
        return "agree"
    if r == "treo" or r == "":
        return "treo"
    return "disagree"


def _parse_n(s):
    """Suy int tu chuoi. '' / khong-so -> None."""
    s = (s or "").strip()
    if s == "":
        return None
    try:
        return int(s)
    except ValueError:
        return None


_FRAC_RE = re.compile(r"(\d+)\s*/\s*(\d+)")
# Word-form dem THAN-TRONG: 'N kill' / 'ca N' (khi khong co 'a/b', vd seed row3 '3 kill' vs 'ca 3').
# HEP co-y: chi bat "so + kill" hoac "ca + so" — KHONG bat so tu-do (tranh nuot so trong ten cell/tool).
_COUNT_KILL_RE = re.compile(r"(\d+)\s*kill", re.IGNORECASE)
_COUNT_CA_RE = re.compile(r"\bca\s+(\d+)", re.IGNORECASE)


def _extract_denom(label):
    """Suy mau-so tu label. Uu-tien '... a/b ...' -> b (int). Neu khong co 'a/b',
    thu word-form THAN-TRONG: 'N kill' hoac 'ca N' -> N (dem su-kien). Khong suy duoc -> None.
    (Word-form hep co-y: chi khop khi so DINH truc-tiep vao 'kill' / sau 'ca'.)"""
    m = _FRAC_RE.search(label or "")
    if m:
        return int(m.group(2))
    lab = label or ""
    m = _COUNT_KILL_RE.search(lab)
    if m:
        return int(m.group(1))
    m = _COUNT_CA_RE.search(lab)
    if m:
        return int(m.group(1))
    return None


def _disagree_kind(row):
    """Phan-loai mot dong DISAGREE theo mau-so:
      'count-mismatch'  neu n_tool != n_eye (ca hai co so)
      'label-mismatch'  neu n_tool == n_eye (ca hai co so, > 0)
      'khong-ro-n'      neu thieu mot/ca-hai n
    (Chi co y-nghia khi dong la disagree/treo; report goi dung cho khoi do.)"""
    nt = _parse_n(row.get("n_tool", ""))
    ne = _parse_n(row.get("n_eye", ""))
    if nt is None or ne is None:
        return "khong-ro-n"
    if nt != ne:
        return "count-mismatch"
    return "label-mismatch"


def cmd_add(a):
    nt = a.n_tool if a.n_tool is not None else ""
    ne = a.n_eye if a.n_eye is not None else ""
    # tu suy n tu label neu nguoi dung khong truyen (tien loi, KHONG bat buoc)
    if nt == "":
        d = _extract_denom(a.tool_label)
        if d is not None:
            nt = str(d)
    if ne == "":
        d = _extract_denom(a.eye_label)
        if d is not None:
            ne = str(d)
    row = {
        "date": a.date, "tape": a.tape, "cell": a.cell,
        "tool_label": a.tool_label, "eye_label": a.eye_label,
        "n_tool": str(nt), "n_eye": str(ne),
        "who": a.who, "resolved": a.resolved, "note": a.note or "",
    }
    _append_row(a.csv, row)
    print(f"[add] {a.date} {a.tape} {a.cell} | {_tool_family(a.tool_label)} | "
          f"n_tool={row['n_tool'] or '-'} n_eye={row['n_eye'] or '-'} | resolved={a.resolved} -> {a.csv}")
    return 0


def cmd_seed(a):
    existing = _read(a.csv)
    have = {_key(r) for r in existing}
    added = 0
    for vals in SEED_ROWS:
        row = dict(zip(COLS, vals))
        if _key(row) in have:
            continue
        _append_row(a.csv, row)
        have.add(_key(row))
        added += 1
    print(f"[seed] them {added}/{len(SEED_ROWS)} dong (bo qua {len(SEED_ROWS)-added} da co) -> {a.csv}")
    return 0


def cmd_migrate(a):
    """Nang CSV v1 -> v2: them cot n_tool/n_eye, dien tu tool_label/eye_label dang 'a/b'.
    Idempotent. Neu da v2 -> chi bao 'da v2' (khong dong file). --dry-run chi in."""
    if not os.path.exists(a.csv):
        print(f"[migrate] khong tim thay {a.csv} -> khong lam gi")
        return 0
    was_v1 = _is_v1_csv(a.csv)
    rows = _read(a.csv)  # da normalize du COLS keys
    filled = 0
    for row in rows:
        # chi dien khi con rong (idempotent: khong ghi de gia-tri da co)
        if _parse_n(row.get("n_tool", "")) is None:
            d = _extract_denom(row.get("tool_label", ""))
            if d is not None:
                row["n_tool"] = str(d)
                filled += 1
        if _parse_n(row.get("n_eye", "")) is None:
            d = _extract_denom(row.get("eye_label", ""))
            if d is not None:
                row["n_eye"] = str(d)
                filled += 1
    if a.dry_run:
        print(f"[migrate --dry-run] v1={was_v1}  dong={len(rows)}  se-dien {filled} o n (tu 'a/b')")
        for row in rows:
            print(f"    {row['tape']:8s} {row['cell']:6s} | n_tool={row['n_tool'] or '-':>3} "
                  f"n_eye={row['n_eye'] or '-':>3} | {row['tool_label'][:40]}")
        return 0
    _write_all(a.csv, rows)  # luon viet lai voi header v2 (nang header cho CSV v1)
    print(f"[migrate] {a.csv}: v1->v2={'YES' if was_v1 else '(da v2)'}  "
          f"dong={len(rows)}  dien {filled} o n tu 'a/b'. Header gio = {len(COLS)} cot.")
    return 0


def _find_row_index(rows, a):
    """Tra index (0-based trong list rows) cua dong can resolve, tu --id (1-based tinh CA header:
    header=1 nen dong du-lieu dau = 2) HOAC --match (substring, phai khop DUY-NHAT 1).
    Loi -> (None, thong-diep)."""
    if a.id is not None and a.match is not None:
        return None, "chi duoc mot trong --id / --match, khong ca hai"
    if a.id is not None:
        # id tinh ca header: id=2 -> rows[0]
        idx = a.id - 2
        if idx < 0 or idx >= len(rows):
            return None, f"--id {a.id} ngoai pham-vi (co {len(rows)} dong du-lieu, id hop-le 2..{len(rows)+1})"
        return idx, None
    if a.match is not None:
        needle = a.match.strip().lower()
        hits = []
        for i, row in enumerate(rows):
            hay = " ".join(str(row.get(c, "")) for c in ("tool_label", "eye_label", "cell", "tape")).lower()
            if needle in hay:
                hits.append(i)
        if not hits:
            return None, f"--match '{a.match}' khong khop dong nao"
        if len(hits) > 1:
            desc = "; ".join(f"[id={i+2}] {rows[i]['tape']} {rows[i]['cell']} {rows[i]['tool_label'][:30]}"
                             for i in hits)
            return None, f"--match '{a.match}' khop {len(hits)} dong (phai duy-nhat): {desc}"
        return hits[0], None
    return None, "phai truyen --id HOAC --match"


def cmd_resolve(a):
    rows = _read(a.csv)
    if not rows:
        print(f"[resolve] CSV rong / khong ton tai: {a.csv}")
        return 1
    idx, err = _find_row_index(rows, a)
    if err:
        print(f"[resolve] LOI: {err}")
        return 1
    row = rows[idx]
    old = row.get("resolved", "")
    to = a.to
    if to == "ratify":
        newval = f"ratify-{_date.today().isoformat()}"
    else:
        newval = to  # eye-thang / tool-thang
    row["resolved"] = newval
    if a.note_append:
        base = row.get("note", "")
        row["note"] = (base + " | " if base else "") + a.note_append
    _write_all(a.csv, rows)
    print(f"[resolve] id={idx+2} {row['tape']} {row['cell']} | "
          f"'{old}' -> '{newval}'  ({_classify(old)}->{_classify(newval)}) -> {a.csv}")
    return 0


def _rate_block(title, groups):
    """groups: dict key -> {'agree':n,'disagree':n,'treo':n}. In bang + ty-le bat-dong."""
    lines = [f"  {title}:"]
    if not groups:
        lines.append("    (khong co dong)")
        return "\n".join(lines)
    width = max(len(str(k)) for k in groups) if groups else 4
    for k in sorted(groups):
        g = groups[k]
        tot = g["agree"] + g["disagree"] + g["treo"]
        settled = g["agree"] + g["disagree"]
        rate = (g["disagree"] / settled) if settled else 0.0
        rate_s = f"{rate*100:.0f}%" if settled else "n/a"
        lines.append(
            f"    {str(k).ljust(width)} | dong={tot:2d}  agree={g['agree']:2d}  "
            f"disagree={g['disagree']:2d}  treo={g['treo']:2d}  | bat-dong(da-go)={rate_s}"
        )
    return "\n".join(lines)


def _denom_breakdown(rows):
    """Trong cac dong BAT-DONG (disagree+treo — tuc 'nghi/da bat-dong'), dem theo loai mau-so:
    count-mismatch / label-mismatch / khong-ro-n."""
    kinds = {"count-mismatch": 0, "label-mismatch": 0, "khong-ro-n": 0}
    for r in rows:
        cls = _classify(r.get("resolved", ""))
        if cls in ("disagree", "treo"):
            kinds[_disagree_kind(r)] += 1
    return kinds


def cmd_report(a):
    rows = _read(a.csv)
    by_tool = defaultdict(lambda: {"agree": 0, "disagree": 0, "treo": 0})
    by_cell = defaultdict(lambda: {"agree": 0, "disagree": 0, "treo": 0})
    tot = {"agree": 0, "disagree": 0, "treo": 0}
    for r in rows:
        cls = _classify(r.get("resolved", ""))
        by_tool[_tool_family(r.get("tool_label", ""))][cls] += 1
        by_cell[_cell_type(r.get("cell", ""))][cls] += 1
        tot[cls] += 1
    denom = _denom_breakdown(rows)

    if a.json:
        import json as _json
        out = {
            "n_rows": len(rows),
            "total": tot,
            "per_tool": {k: dict(v) for k, v in by_tool.items()},
            "per_cell": {k: dict(v) for k, v in by_cell.items()},
            "denom_breakdown": denom,  # trong khoi bat-dong (disagree+treo)
        }
        print(_json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    print("═══ CALIB LEDGER REPORT (v2) ═══")
    print(f"  CSV: {a.csv}   dong: {len(rows)}")
    settled_tot = tot["agree"] + tot["disagree"]
    trate = (tot["disagree"] / settled_tot) if settled_tot else 0.0
    print(f"  TONG: agree={tot['agree']}  disagree={tot['disagree']}  treo={tot['treo']}  "
          f"| bat-dong(da-go)={trate*100:.0f}% (treo chua go)")
    print(_rate_block("PER-TOOL (ho tool = token dau tool_label)", by_tool))
    print(_rate_block("PER-CELL-TYPE (§X gom §X.*)", by_cell))
    print("  BREAKDOWN MAU-SO (trong khoi bat-dong = disagree+treo):")
    tot_dis = sum(denom.values())
    print(f"    count-mismatch (n_tool≠n_eye, bat-dong DEM)     = {denom['count-mismatch']}")
    print(f"    label-mismatch (n_tool=n_eye, bat-dong NHAN)    = {denom['label-mismatch']}")
    print(f"    khong-ro-n     (thieu mot/ca-hai mau-so)        = {denom['khong-ro-n']}")
    print(f"    (tong khoi bat-dong = {tot_dis})")
    print("  Ghi chu: 'bat-dong(da-go)' = disagree/(agree+disagree). 'treo' = nghi bat-dong CHUA go.")
    print("           DEM = hai ben dem tong khac nhau (calib mau-so truoc). NHAN = dong tong, khac nhan.")
    return 0


# ─── SELF-TEST ────────────────────────────────────────────────────────────────
def cmd_selftest(_a):
    fails = []

    def check(cond, msg):
        if not cond:
            fails.append(msg)

    # helpers thuan
    check(_tool_family("audit_render-band GAN 10/12") == "audit_render-band", "tool_family head")
    check(_tool_family("") == "(rong)", "tool_family rong")
    check(_cell_type("§4.2") == "§4", "cell_type §4.2->§4")
    check(_cell_type("§4.1") == "§4", "cell_type §4.1->§4")
    check(_cell_type("§6") == "§6", "cell_type §6")
    check(_classify("treo") == "treo", "classify treo")
    check(_classify("") == "treo", "classify rong->treo")
    check(_classify("ratify-2026-07-02") == "agree", "classify ratify->agree")
    check(_classify("eye-thang") == "disagree", "classify eye-thang->disagree")
    check(_classify("tool-thang") == "disagree", "classify tool-thang->disagree")
    # n-parsing + denom-extract + disagree-kind
    check(_parse_n("") is None, "parse_n rong->None")
    check(_parse_n("12") == 12, "parse_n 12")
    check(_parse_n("x") is None, "parse_n x->None")
    check(_extract_denom("audit_render-band GAN+TRUNG on-body 10/12") == 12, "extract_denom 10/12->12")
    check(_extract_denom("ftf-band head 8/17") == 17, "extract_denom 8/17->17")
    check(_extract_denom("Phat chat-duyet 'ok het'") is None, "extract_denom no-frac->None")
    # word-form than-trong (seed row3): 'N kill' + 'ca N'
    check(_extract_denom("intersect-death-window nghi FP killer-POV 3 kill") == 3, "extract_denom '3 kill'->3")
    check(_extract_denom("eye-triage ALIVE ca 3, kill that") == 3, "extract_denom 'ca 3'->3")
    check(_extract_denom("DATA §4 (t74+t75) full") is None, "extract_denom no-count->None")
    check(_disagree_kind({"n_tool": "12", "n_eye": "23"}) == "count-mismatch", "kind count-mismatch")
    check(_disagree_kind({"n_tool": "3", "n_eye": "3"}) == "label-mismatch", "kind label-mismatch")
    check(_disagree_kind({"n_tool": "", "n_eye": "3"}) == "khong-ro-n", "kind khong-ro-n")

    tmp = tempfile.mkdtemp(prefix="calib_selftest_")
    csv_path = os.path.join(tmp, "ledger.csv")

    class NS:
        pass

    try:
        # add mot dong disagree — auto-suy n tu label 'a/b'
        ns = NS(); ns.csv = csv_path
        ns.date = "2026-07-02"; ns.tape = "t99"; ns.cell = "§4.2"
        ns.tool_label = "footool-band 1/2"; ns.eye_label = "eye X 4/5"
        ns.who = "may-vs-may"; ns.resolved = "eye-thang"; ns.note = ""
        ns.n_tool = None; ns.n_eye = None
        cmd_add(ns)
        rows = _read(csv_path)
        check(len(rows) == 1, f"read sau add = 1 (got {len(rows)})")
        check(rows[0]["resolved"] == "eye-thang", "resolved doc lai")
        check(rows[0]["n_tool"] == "2", f"add auto-suy n_tool=2 (got {rows[0]['n_tool']})")
        check(rows[0]["n_eye"] == "5", f"add auto-suy n_eye=5 (got {rows[0]['n_eye']})")

        # header v2 dung thu-tu
        with open(csv_path, "r", encoding="utf-8") as f:
            hdr = f.readline().strip()
        check(hdr == ",".join(COLS), f"header v2 = {','.join(COLS)} (got {hdr})")

        # seed idempotent: goi 2 lan -> len = 1 + len(SEED_ROWS), lan 2 khong them
        cmd_seed(ns)
        n_after1 = len(_read(csv_path))
        check(n_after1 == 1 + len(SEED_ROWS), f"sau seed lan1 = {1+len(SEED_ROWS)} (got {n_after1})")
        cmd_seed(ns)
        n_after2 = len(_read(csv_path))
        check(n_after2 == n_after1, f"seed lan2 idempotent (got {n_after2} vs {n_after1})")

        # seed dien dung n cho 3 dong dau (12/23, 17/24, 3/3), rong cho ratify
        rows = _read(csv_path)
        seed_by_tape = {(r["tape"], r["cell"]): r for r in rows}
        r1 = seed_by_tape[("t73", "§4.2")]
        check(r1["n_tool"] == "12" and r1["n_eye"] == "23", f"seed1 n=12/23 (got {r1['n_tool']}/{r1['n_eye']})")
        r2 = seed_by_tape[("t75", "§4.2")]
        check(r2["n_tool"] == "17" and r2["n_eye"] == "24", f"seed2 n=17/24 (got {r2['n_tool']}/{r2['n_eye']})")
        r3 = seed_by_tape[("t73", "§4.1")]
        check(r3["n_tool"] == "3" and r3["n_eye"] == "3", f"seed3 n=3/3 (got {r3['n_tool']}/{r3['n_eye']})")
        r4 = seed_by_tape[("t74/t75", "§4")]
        check(r4["n_tool"] == "" and r4["n_eye"] == "", f"seed4 (ratify) n rong (got {r4['n_tool']}/{r4['n_eye']})")

        # report-agg + denom breakdown
        rows = _read(csv_path)
        by_tool = defaultdict(lambda: {"agree": 0, "disagree": 0, "treo": 0})
        for r in rows:
            by_tool[_tool_family(r["tool_label"])][_classify(r["resolved"])] += 1
        agg = {"agree": 0, "disagree": 0, "treo": 0}
        for g in by_tool.values():
            for k in agg:
                agg[k] += g[k]
        check(agg["treo"] == 2, f"tong treo = 2 (2 seed treo) got {agg['treo']}")
        check(agg["agree"] == 1, f"tong agree = 1 (ratify seed) got {agg['agree']}")
        check(agg["disagree"] == 2, f"tong disagree = 2 (eye-thang seed + footool) got {agg['disagree']}")
        denom = _denom_breakdown(rows)
        # khoi bat-dong = disagree(2) + treo(2) = 4 dong.
        #   footool 2/5 (disagree)     -> count-mismatch
        #   t73 §4.1 3/3 (disagree)    -> label-mismatch
        #   t73 §4.2 12/23 (treo)      -> count-mismatch
        #   t75 §4.2 17/24 (treo)      -> count-mismatch
        check(denom["count-mismatch"] == 3, f"denom count-mismatch=3 (got {denom['count-mismatch']})")
        check(denom["label-mismatch"] == 1, f"denom label-mismatch=1 (got {denom['label-mismatch']})")
        check(denom["khong-ro-n"] == 0, f"denom khong-ro-n=0 (got {denom['khong-ro-n']})")

        # ── RESOLVE: doi dong treo t73 §4.2 -> tool-thang bang --match
        rs = NS(); rs.csv = csv_path
        rs.id = None; rs.match = "audit_render-band"; rs.to = "tool-thang"; rs.note_append = "test-resolve"
        rc = cmd_resolve(rs)
        check(rc == 0, "resolve --match rc=0")
        rows = _read(csv_path)
        rr = {(r["tape"], r["cell"]): r for r in rows}[("t73", "§4.2")]
        check(rr["resolved"] == "tool-thang", f"resolve doi -> tool-thang (got {rr['resolved']})")
        check("test-resolve" in rr["note"], "resolve note-append noi vao note")
        # sau resolve: treo con 1 (t75), disagree len 3
        agg2 = {"agree": 0, "disagree": 0, "treo": 0}
        for r in rows:
            agg2[_classify(r["resolved"])] += 1
        check(agg2["treo"] == 1, f"sau resolve treo=1 (got {agg2['treo']})")
        check(agg2["disagree"] == 3, f"sau resolve disagree=3 (got {agg2['disagree']})")

        # ── RESOLVE bang --id: ratify dong ftf (t75 §4.2). Tim id that.
        rows = _read(csv_path)
        target_i = next(i for i, r in enumerate(rows) if (r["tape"], r["cell"]) == ("t75", "§4.2"))
        rs2 = NS(); rs2.csv = csv_path
        rs2.id = target_i + 2; rs2.match = None; rs2.to = "ratify"; rs2.note_append = ""
        rc2 = cmd_resolve(rs2)
        check(rc2 == 0, "resolve --id rc=0")
        rows = _read(csv_path)
        rr2 = {(r["tape"], r["cell"]): r for r in rows}[("t75", "§4.2")]
        check(rr2["resolved"].startswith("ratify-"), f"resolve --id -> ratify-<today> (got {rr2['resolved']})")

        # resolve loi: --match khong duy-nhat (ca 'eye' xuat hien nhieu) -> rc=1
        rs3 = NS(); rs3.csv = csv_path
        rs3.id = None; rs3.match = "eye"; rs3.to = "eye-thang"; rs3.note_append = ""
        check(cmd_resolve(rs3) == 1, "resolve --match khong duy-nhat -> rc=1")
        # resolve loi: --id ngoai pham-vi -> rc=1
        rs4 = NS(); rs4.csv = csv_path
        rs4.id = 999; rs4.match = None; rs4.to = "eye-thang"; rs4.note_append = ""
        check(cmd_resolve(rs4) == 1, "resolve --id ngoai pham-vi -> rc=1")

        # ── MIGRATE: tao CSV v1 (khong co n_tool/n_eye) roi migrate -> dien n tu 'a/b'
        v1_path = os.path.join(tmp, "v1.csv")
        with open(v1_path, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=COLS_V1)
            w.writeheader()
            w.writerow({"date": "2026-07-02", "tape": "t73", "cell": "§4.2",
                        "tool_label": "audit_render-band 10/12", "eye_label": "eye NGOAI 13/23",
                        "who": "may-vs-may", "resolved": "treo", "note": ""})
            w.writerow({"date": "2026-07-02", "tape": "t74", "cell": "§4",
                        "tool_label": "DATA full", "eye_label": "Phat ok",
                        "who": "phat", "resolved": "ratify-2026-07-02", "note": ""})
        check(_is_v1_csv(v1_path), "detect v1 CSV truoc migrate")
        mg = NS(); mg.csv = v1_path; mg.dry_run = False
        cmd_migrate(mg)
        check(not _is_v1_csv(v1_path), "sau migrate khong con v1 (header co n_tool)")
        mrows = _read(v1_path)
        m1 = mrows[0]
        check(m1["n_tool"] == "12" and m1["n_eye"] == "23",
              f"migrate dien n 12/23 tu 'a/b' (got {m1['n_tool']}/{m1['n_eye']})")
        m2 = mrows[1]
        check(m2["n_tool"] == "" and m2["n_eye"] == "", "migrate dong khong-frac -> n rong")
        # migrate idempotent: chay lai khong doi
        before = _read(v1_path)
        cmd_migrate(mg)
        after = _read(v1_path)
        check(before == after, "migrate idempotent (chay lai khong doi)")

    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    if fails:
        print("SELF-TEST FAIL:")
        for m in fails:
            print("  x " + m)
        return 1
    print("SELF-TEST OK (helpers + n-parse + add-auto-n + seed-idempotent + report+denom + "
          "resolve(id/match/err) + migrate(v1->v2/idempotent) + header roundtrip)")
    return 0


def main():
    ap = argparse.ArgumentParser(
        description="So-cai dung-sai tool-vs-mat v2: add/resolve/report/seed/migrate + hai mau-so n_tool/n_eye.")
    ap.add_argument("--csv", default=DEFAULT_CSV, help=f"duong CSV (mac dinh {DEFAULT_CSV})")
    sub = ap.add_subparsers(dest="cmd")

    pa = sub.add_parser("add", help="ghi mot dong bat-dong/duyet moi")
    pa.add_argument("--date", required=True, help="YYYY-MM-DD")
    pa.add_argument("--tape", required=True, help="vd t73")
    pa.add_argument("--cell", required=True, help="vd §4.2")
    pa.add_argument("--tool-label", dest="tool_label", required=True, help="nhan+nguon con-so tool")
    pa.add_argument("--eye-label", dest="eye_label", required=True, help="nhan mat")
    pa.add_argument("--n-tool", dest="n_tool", default=None, help="mau-so ben tool (tu suy tu 'a/b' neu bo trong)")
    pa.add_argument("--n-eye", dest="n_eye", default=None, help="mau-so ben mat (tu suy tu 'a/b' neu bo trong)")
    pa.add_argument("--who", required=True, help="may-vs-may / may-doc / phat")
    pa.add_argument("--resolved", required=True,
                    help="treo / eye-thang / tool-thang / ratify-YYYY-MM-DD / (tu-do)")
    pa.add_argument("--note", default="", help="ghi chu tu-do")
    pa.set_defaults(func=cmd_add)

    prs = sub.add_parser("resolve", help="doi trang-thai dong TREO (--id / --match ... --to ...)")
    prs.add_argument("--id", type=int, default=None,
                     help="so-dong 1-based tinh CA header (dong du-lieu dau = 2). Xem 'report --json'/CSV.")
    prs.add_argument("--match", default=None,
                     help="substring khop tool_label/eye_label/cell/tape; phai khop DUY-NHAT 1 dong")
    prs.add_argument("--to", required=True, choices=["eye-thang", "tool-thang", "ratify"],
                     help="dich trang-thai (ratify -> 'ratify-<today>')")
    prs.add_argument("--note-append", dest="note_append", default="", help="noi-them vao note")
    prs.set_defaults(func=cmd_resolve)

    pr = sub.add_parser("report", help="in ty-le bat-dong per-tool + per-cell + breakdown dem-vs-nhan")
    pr.add_argument("--json", action="store_true", help="xuat JSON may-doc")
    pr.set_defaults(func=cmd_report)

    ps = sub.add_parser("seed", help="ghi 4 dong that 2026-07-02 (idempotent)")
    ps.set_defaults(func=cmd_seed)

    pm = sub.add_parser("migrate", help="nang CSV v1->v2 (them n_tool/n_eye, dien tu 'a/b'). Idempotent.")
    pm.add_argument("--dry-run", dest="dry_run", action="store_true", help="chi in du-tinh, khong ghi")
    pm.set_defaults(func=cmd_migrate)

    # --selftest la CO cap-tren (khong subcommand) — chay self-test khong dung CSV that.
    ap.add_argument("--selftest", action="store_true",
                    help="chay self-test noi-bo (khong dung CSV that)")

    a = ap.parse_args()
    if getattr(a, "selftest", False):
        return cmd_selftest(a)
    if not getattr(a, "cmd", None):
        ap.print_help()
        return 0
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
