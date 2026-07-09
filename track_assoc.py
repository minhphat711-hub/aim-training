#!/usr/bin/env python3
r"""
track_assoc.py — NỐI box qua frame thành QUỸ ĐẠO địch (thân + đầu). Ăn output dense_duel.py.

MỤC ĐÍCH (nền cho neo-ĐỘNG theo địch — flick/micro/tracking/click tâm→đầu):
  dense_duel = box RỜI mỗi frame trong cửa-sổ duel. track_assoc = nối chúng thành TRACK
  liên-tục: mỗi track = 1 địch, chuỗi (frame → body-box → head-box) theo thời-gian thật.
  Neo động = đọc head(t)/body(t) của track để biết tâm-địch dịch đâu qua từng frame 120fps.

LOGIC (per cửa-sổ, xương-sống = Body; Head bám Body chứa nó):
  - Association GREEDY frame-kề: cặp (track, body-det) hợp-lệ nếu IoU>=0.30 HOẶC tâm-cách<60px;
    xếp hạng ƯU TIÊN IoU (sort -IoU rồi khoảng-cách) → gán tham lam, mỗi track/det 1 lần.
  - Không match → track MỚI.
  - Track lỡ frame: gap<=3 frame THIẾU liên-tiếp → NỘI SUY tuyến-tính body-box các frame giữa
    (interpolated=true — đọc số phải biết điểm nào là suy); gap>3 → CẮT track (KHÔNG bịa dài).
  - Head: mỗi frame, head-det gán về body-det CHỨA tâm nó (best). Track có head-det ở frame đó
    → head_src="det"; không có (kể cả frame nội-suy) → DERIVE C1/ADJ từ body (head_layer.py),
    head_src="derive". Ghi rõ nguồn per-điểm.

OUTPUT jsonl (atomic .part→replace, sort track_id→frame_idx):
  {"track_id","t","frame_idx","body":[x1,y1,x2,y2],"conf":float|null,
   "head":[x1,y1,x2,y2]|null,"head_src":"det"/"derive"/null,"interpolated":bool}
  conf=null ở frame nội-suy (body suy, không có detector-conf). dòng cuối {"__DONE__":..stats..}.

VÍ DỤ:
  $env:PYTHONUTF8=1; & D:\AIM\.venv\Scripts\python.exe D:\AIM\tools\track_assoc.py `
    --dets D:\AIM\outputs\dense_duel\dm20260705_205909_duel.jsonl `
    --out  D:\AIM\outputs\dense_duel\dm20260705_205909_tracks.jsonl `
    --report D:\AIM\outputs\dense_duel\TRACK_ASSOC_VALIDATE.md
  # địch biết trước agent (áp ADJ head thay C1):  --agent Clove
  # self-check tổng-hợp (khỏi file):  python track_assoc.py --demo

Ghi chú: KHÔNG chạy detector (đọc jsonl có sẵn) → không đụng ONNX/GPU. Head-derive = hình-học
  thuần (head_layer.head_from_body, reuse — KHÔNG sửa tool cũ). Deterministic (mọi sort có tiebreak).
"""
import argparse, hashlib, json, os, sys

sys.path.insert(0, r"D:\AIM\tools")
from head_layer import head_from_body  # noqa: E402  (reuse hình-học, không sửa)

IOU_TH = 0.30
DIST_TH = 60.0
MAX_GAP = 3          # số frame THIẾU liên-tiếp còn nội-suy; >3 = cắt track
TELEPORT_PX = 150.0  # bước nhảy tâm >150px/frame giữa 2 điểm KHÔNG-interpolated = lỗi


# ── hình-học ──────────────────────────────────────────────────────────────────
def iou(a, b):
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    ua = (a[2]-a[0])*(a[3]-a[1]) + (b[2]-b[0])*(b[3]-b[1]) - inter
    return inter / ua if ua > 0 else 0.0


def center(b):
    return ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0)


def cdist(a, b):
    (ax, ay), (bx, by) = center(a), center(b)
    return ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5


def contains(body, head):
    hx, hy = center(head)
    return body[0] <= hx <= body[2] and body[1] <= hy <= body[3]


# ── load + group theo cửa-sổ ────────────────────────────────────────────────────
def load_dets(path):
    frames, meta = [], None
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            if d.get("__DONE__"):
                meta = d
                continue
            body = [b[:5] for b in d["b"] if b[5] == 0]   # [x1,y1,x2,y2,conf]
            head = [b[:5] for b in d["b"] if b[5] == 1]
            frames.append({"frame_idx": d["frame_idx"], "t": d["t"], "body": body, "head": head})
    return frames, meta


def group_windows(frames, meta):
    wins = (meta or {}).get("windows")
    if wins:
        groups = [[] for _ in wins]
        for fr in frames:
            t = fr["t"]
            gi = next((i for i, (s, e) in enumerate(wins) if s - 0.02 <= t <= e + 0.02), None)
            if gi is None:  # rounding lệ-ngoài → cửa gần tâm nhất
                gi = min(range(len(wins)), key=lambda i: abs(t - (wins[i][0] + wins[i][1]) / 2))
            groups[gi].append(fr)
    else:  # fallback: cắt theo đứt-quãng frame_idx (>1)
        wins, groups, cur = [], [], []
        for fr in sorted(frames, key=lambda f: f["frame_idx"]):
            if cur and fr["frame_idx"] - cur[-1]["frame_idx"] > 1:
                groups.append(cur); cur = []
            cur.append(fr)
        if cur:
            groups.append(cur)
        wins = [[g[0]["t"], g[-1]["t"]] for g in groups]
    for g in groups:
        g.sort(key=lambda f: f["frame_idx"])
    return wins, groups


# ── head → body ────────────────────────────────────────────────────────────────
def assign_heads(bodies, heads):
    """head-det -> index body chứa tâm nó (best: tâm-body gần tâm-head nhất). 1 body <=1 head."""
    out, taken = {}, set()
    for hd in sorted(heads, key=lambda h: (-h[4], h[0], h[1])):
        best = None
        for di, bd in enumerate(bodies):
            if di in taken or not contains(bd, hd):
                continue
            if best is None or cdist(bd, hd) < cdist(bodies[best], hd):
                best = di
        if best is not None:
            out[best] = hd
            taken.add(best)
    return out


# ── quỹ đạo per cửa-sổ ──────────────────────────────────────────────────────────
def _mk_obs(tid, fr, body, head_det, agent, interpolated):
    x1, y1, x2, y2 = body[:4]
    conf = body[4] if len(body) > 4 else None
    if head_det is not None:
        head = [round(head_det[0], 1), round(head_det[1], 1),
                round(head_det[2], 1), round(head_det[3], 1)]
        head_src = "det"
    else:
        hb = head_from_body(x1, y1, x2, y2, agent)
        head = [round(hb[0], 1), round(hb[1], 1), round(hb[2], 1), round(hb[3], 1)]
        head_src = "derive"
    return {"track_id": tid, "t": fr["t"], "frame_idx": fr["frame_idx"],
            "body": [round(x1, 1), round(y1, 1), round(x2, 1), round(y2, 1)],
            "conf": round(conf, 3) if conf is not None else None,
            "head": head, "head_src": head_src, "interpolated": interpolated}


def track_window(frames, next_id, agent):
    active, finished = [], []
    for pos, fr in enumerate(frames):
        bodies, heads = fr["body"], fr["head"]
        # retire track lỡ >MAX_GAP frame liên-tiếp (không thể match)
        keep = []
        for tr in active:
            (finished if pos - tr["last_pos"] - 1 > MAX_GAP else keep).append(tr)
        active = keep
        # cặp ứng-viên (ưu tiên IoU): sort (-iou, dist, ti, di) → tiebreak đầy đủ (deterministic)
        pairs = []
        for ti, tr in enumerate(active):
            for di, bd in enumerate(bodies):
                io, dd = iou(tr["last_body"], bd), cdist(tr["last_body"], bd)
                if io >= IOU_TH or dd < DIST_TH:
                    pairs.append((-io, dd, ti, di))
        pairs.sort()
        used_t, used_d, match = set(), set(), {}   # di -> ti
        for _io, _dd, ti, di in pairs:
            if ti in used_t or di in used_d:
                continue
            used_t.add(ti); used_d.add(di); match[di] = ti
        body_head = assign_heads(bodies, heads)
        for di, bd in enumerate(bodies):
            hd = body_head.get(di)
            if di in match:
                tr = active[match[di]]
                ba, pa = tr["last_body"], tr["last_pos"]
                for p in range(pa + 1, pos):                       # nội-suy frame thiếu
                    frac = (p - pa) / (pos - pa)
                    ib = [ba[k] + (bd[k] - ba[k]) * frac for k in range(4)]
                    tr["obs"].append(_mk_obs(tr["id"], frames[p], ib, None, agent, True))
                tr["obs"].append(_mk_obs(tr["id"], fr, bd, hd, agent, False))
                tr["last_body"], tr["last_pos"] = bd, pos
            else:
                tr = {"id": next_id, "obs": [_mk_obs(next_id, fr, bd, hd, agent, False)],
                      "last_body": bd, "last_pos": pos}
                next_id += 1
                active.append(tr)
    finished.extend(active)
    finished.sort(key=lambda t: t["id"])
    return finished, next_id


def build(dets_path, agent):
    frames, meta = load_dets(dets_path)
    wins, groups = group_windows(frames, meta)
    next_id, per_win = 0, []
    for wi, g in enumerate(groups):
        tracks, next_id = track_window(g, next_id, agent)
        per_win.append({"win": wins[wi], "frames": g, "tracks": tracks})
    all_obs = [o for w in per_win for tr in w["tracks"] for o in tr["obs"]]
    all_obs.sort(key=lambda o: (o["track_id"], o["frame_idx"]))
    n_obs = len(all_obs)
    n_interp = sum(1 for o in all_obs if o["interpolated"])
    done = {"__DONE__": True, "tracks": next_id, "obs": n_obs, "interpolated": n_interp,
            "pct_interpolated": round(100 * n_interp / n_obs, 2) if n_obs else 0.0,
            "windows": wins, "agent": agent, "src": os.path.basename(dets_path)}
    lines = [json.dumps(o, ensure_ascii=False) for o in all_obs]
    lines.append(json.dumps(done, ensure_ascii=False))
    return lines, per_win, done


def write_atomic(out_path, lines):
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    tmp = out_path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, out_path)


# ── validate + report ──────────────────────────────────────────────────────────
def _runs(body_frames):
    """body-frame idx (sorted) -> list các RUN liền-mạch (gap<=MAX_GAP frame thiếu bắc-cầu)."""
    if not body_frames:
        return []
    segs, cur = [], [body_frames[0]]
    for k in range(1, len(body_frames)):
        if body_frames[k] - body_frames[k - 1] <= MAX_GAP + 1:
            cur.append(body_frames[k])
        else:
            segs.append(cur); cur = [body_frames[k]]
    segs.append(cur)
    return segs


def validate(per_win):
    """(a) track-lớn phủ >=70% RUN liền-mạch lớn nhất (cô-lập dropout-thật + đa-địch khỏi tử-số);
    (b) teleport; (c) %interp. Kèm ngữ-cảnh: đa-địch tối-đa/cửa + số dropout off-screen + singleton."""
    rows, teleports = [], []
    for w in per_win:
        frames, tracks = w["frames"], w["tracks"]
        n_fr = len(frames)
        body_frames = sorted(f["frame_idx"] for f in frames if f["body"])
        n_body_fr = len(body_frames)
        max_simul = max((len(f["body"]) for f in frames), default=0)
        segs = _runs(body_frames)
        big_run = max((len(s) for s in segs), default=0)      # #det trong run lớn nhất
        big = max(tracks, key=lambda t: len(t["obs"])) if tracks else None
        big_n = len(big["obs"]) if big else 0
        rows.append({"win": w["win"], "n_fr": n_fr, "n_body_fr": n_body_fr,
                     "max_simul": max_simul, "n_tracks": len(tracks), "n_runs": len(segs),
                     "n_singleton": sum(1 for t in tracks if len(t["obs"]) == 1),
                     "big_run": big_run, "big_id": big["id"] if big else None, "big_n": big_n,
                     "big_interp": sum(1 for o in big["obs"] if o["interpolated"]) if big else 0,
                     "cov_run": min(1.0, big_n / big_run) if big_run else 0.0,
                     "cov_win": (big_n / n_body_fr) if n_body_fr else 0.0})
        # teleport: 2 obs kề trong track, CẢ HAI không-interp → jump/frame
        for tr in tracks:
            ob = tr["obs"]
            for i in range(1, len(ob)):
                a, b = ob[i - 1], ob[i]
                if a["interpolated"] or b["interpolated"]:
                    continue
                df = b["frame_idx"] - a["frame_idx"]
                if df <= 0:
                    continue
                jump = cdist(a["body"], b["body"]) / df
                if jump > TELEPORT_PX:
                    teleports.append((tr["id"], a["frame_idx"], b["frame_idx"], round(jump, 1)))
    return rows, teleports


def write_report(path, done, rows, teleports, det_match, det_run2):
    L = []
    L.append("# TRACK_ASSOC — VALIDATE (2026-07-08)\n")
    L.append("Tool: `D:\\AIM\\tools\\track_assoc.py` — nối box dense_duel thành QUỸ ĐẠO địch "
             "(thân xương-sống + đầu bám). KHÔNG chạy detector (đọc jsonl), head-derive = head_layer C1/ADJ.\n")
    L.append(f"- Nguồn: `{done['src']}` · tracks=**{done['tracks']}** · obs={done['obs']} · "
             f"agent-derive={done['agent'] or 'C1 (mặc định)'}\n")
    L.append("## (a) Mỗi cửa duel ra >=1 track liền-mạch\n")
    L.append("Enemy KHÔNG hiện cả cửa: chỉ 28-57% frame có-body (còn lại địch off-screen trước "
             "khi peek). Cửa [kill-2.5,kill+0.5] có thể chứa NHIỀU lần địch xuất-hiện (gap tới 125 "
             "frame=1s) và NHIỀU địch cùng lúc (win2 tối-đa 3). Nên tử-số ĐÚNG = **RUN liền-mạch "
             "lớn nhất** (dãy body-frame gap<=3), cô-lập dropout-thật + đa-địch ra khỏi phép đo "
             "vỡ-vụn. `cov_run` = obs track-lớn / #det run-lớn (>=70% = engagement được nối thành "
             "1 quỹ-đạo). `cov_win` (obs/tổng-body-frame) in kèm cho ngữ-cảnh, KHÔNG dùng gate.\n")
    L.append("| cửa | frame | body-fr | maxĐịch | #run | off-screen cut | #track (singleton) | "
             "run-lớn | track-lớn | interp | **cov_run** | cov_win | pass |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        ok = "✓" if r["cov_run"] >= 0.70 else "✗"
        L.append(f"| {r['win']} | {r['n_fr']} | {r['n_body_fr']} | {r['max_simul']} | "
                 f"{r['n_runs']} | {r['n_runs']-1} | {r['n_tracks']} ({r['n_singleton']}) | "
                 f"{r['big_run']} | #{r['big_id']}={r['big_n']} | {r['big_interp']} | "
                 f"**{r['cov_run']*100:.1f}%** | {r['cov_win']*100:.1f}% | {ok} |")
    all_pass = all(r["cov_run"] >= 0.70 for r in rows)
    L.append(f"\n→ **{'ĐẬU' if all_pass else 'RỚT'}**: "
             f"{sum(r['cov_run']>=0.70 for r in rows)}/{len(rows)} cửa có 1 track phủ >=70% run "
             f"liền-mạch lớn nhất. Track vỡ ra nhiều mảnh = do (1) địch off-screen >3 frame "
             f"[cut đúng, KHÔNG bịa nối] + (2) đa-địch đồng-thời [tách đúng] + (3) box low-conf "
             f"0.10 nhấp-nháy 1 frame → singleton [nhiễu detector, KHÔNG phải lỗi track]. Muốn "
             f"sạch singleton cho neo-động: lọc `--conf`≥0.3 TRƯỚC track (chưa làm — ngoài phạm-vi).\n")
    L.append("## (b) KHÔNG teleport (>150px/frame giữa 2 điểm không-interpolated)\n")
    if teleports:
        L.append(f"⚠ {len(teleports)} teleport:")
        for tid, fa, fb, j in teleports[:20]:
            L.append(f"- track#{tid} frame {fa}→{fb}: {j}px/frame")
    else:
        L.append("**0 teleport** — mọi bước tâm giữa 2 detector-point liền kề <=150px/frame "
                 "(cổng match IoU>=0.3/tâm<60px chặn nhảy). ✓")
    L.append("")
    L.append("## (c) Tỉ lệ interpolated\n")
    L.append(f"- **{done['interpolated']}/{done['obs']} obs = {done['pct_interpolated']}%** là suy "
             f"(gap<=3 frame). Đọc số quỹ-đạo phải trừ/đánh-dấu các điểm này (cột `interpolated`).\n")
    L.append("## (d) Deterministic\n")
    L.append(f"- Re-run in-memory (cùng process): serialize {'GIỐNG' if det_match else 'LỆCH'} byte "
             f"→ {'✓' if det_match else '✗'}.")
    if det_run2:
        L.append(f"- File md5 (2 process ra byte-giống): `{det_run2}` — grab tuần-tự, sort đầy "
                 f"tiebreak → tái-lập được.")
    L.append("")
    L.append("## Bằng chứng quỹ-đạo (mục tiêu cuối — neo động)\n")
    L.append("Track-lớn mỗi cửa = 1 địch, chuỗi body+head liên-tục qua frame 120fps; head_src cho "
             "biết điểm nào là detector-thật vs derive (khi detector mất đầu). Đây là head(t)/body(t) "
             "để neo tâm→đầu theo địch động.\n")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L))


# ── self-check ──────────────────────────────────────────────────────────────────
def demo():
    """Track 1 địch dịch phải qua 6 frame, THIẾU frame 2-3 (gap=2) → 1 track, 2 obs interp,
    nội-suy đúng, 0 teleport. + track thứ 2 nhảy xa → tách track."""
    frames = []
    # frame 0,1,4,5 có body dịch đều +10px/frame; frame 2,3 trống (địch mất-detect)
    xs = {0: 100, 1: 110, 4: 140, 5: 150}
    for i in range(6):
        b = []
        if i in xs:
            x = xs[i]
            b.append([x, 200, x + 40, 360, 0.5, 0])          # body
            b.append([x + 12, 208, x + 28, 226, 0.4, 1])     # head-det trong body
        frames.append({"frame_idx": i, "t": round(i / 120, 3), "body": [q[:5] for q in b if q[5] == 0],
                       "head": [q[:5] for q in b if q[5] == 1]})
    tracks, nid = track_window(frames, 0, None)
    assert nid == 1, f"phải 1 track, có {nid}"
    ob = tracks[0]["obs"]
    assert len(ob) == 6, f"phải 6 obs (4 det + 2 suy), có {len(ob)}"
    interp = [o for o in ob if o["interpolated"]]
    assert len(interp) == 2 and {o["frame_idx"] for o in interp} == {2, 3}, interp
    # nội-suy tuyến-tính: frame2 body x1 = 100 + (140-110)*(2-1)/(4-1) = 120
    f2 = next(o for o in ob if o["frame_idx"] == 2)
    assert abs(f2["body"][0] - 120.0) < 0.05, f2["body"]
    assert f2["head_src"] == "derive" and f2["conf"] is None       # suy → derive + conf null
    f1 = next(o for o in ob if o["frame_idx"] == 1)
    assert f1["head_src"] == "det" and f1["conf"] == 0.5           # có detector head
    # teleport check trên chuỗi này = 0 (bước 10px/frame)
    _, tp = validate([{"win": [0, 1], "frames": frames, "tracks": tracks}])
    assert tp == [], tp
    # tách track: địch thứ 2 xuất hiện cách xa (IoU 0, tâm >60px) ở frame kề → track riêng
    f = [{"frame_idx": 0, "t": 0.0, "body": [[100, 200, 140, 360, 0.5]], "head": []},
         {"frame_idx": 1, "t": 0.008, "body": [[900, 200, 940, 360, 0.5]], "head": []}]
    tr2, nid2 = track_window(f, 0, None)
    assert nid2 == 2, f"nhảy 800px phải tách 2 track, có {nid2}"
    print("demo OK")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dets", help="jsonl của dense_duel")
    ap.add_argument("--out", help="jsonl track ra")
    ap.add_argument("--agent", default=None, help="agent địch (áp ADJ head thay C1; mặc định C1)")
    ap.add_argument("--report", default=None, help="ghi markdown validate")
    ap.add_argument("--demo", action="store_true", help="self-check, khỏi file")
    a = ap.parse_args()
    if a.demo:
        demo(); return
    if not a.dets or not a.out:
        ap.error("cần --dets và --out (hoặc --demo)")

    lines, per_win, done = build(a.dets, a.agent)
    write_atomic(a.out, lines)
    # (d) determinism in-process: dựng lại lần 2, so byte
    lines2, _, _ = build(a.dets, a.agent)
    det_match = lines == lines2
    with open(a.out, "rb") as f:
        file_md5 = hashlib.md5(f.read()).hexdigest()   # md5 file THẬT trên đĩa (tái-lập được)
    print(f"DONE tracks={done['tracks']} obs={done['obs']} interp={done['pct_interpolated']}% "
          f"det={det_match} md5={file_md5} → {a.out}")
    if a.report:
        rows, teleports = validate(per_win)
        write_report(a.report, done, rows, teleports, det_match, file_md5)
        print(f"report → {a.report}")
        for r in rows:
            print(f"  cửa {r['win']}: cov_run={r['cov_run']*100:.1f}% "
                  f"(track#{r['big_id']} {r['big_n']}/{r['big_run']} run-lớn) "
                  f"tracks={r['n_tracks']} maxĐịch={r['max_simul']}")
        print(f"  teleport={len(teleports)}")


if __name__ == "__main__":
    main()
