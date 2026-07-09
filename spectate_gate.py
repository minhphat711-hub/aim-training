#!/usr/bin/env python3
"""spectate_gate.py — bo loc PHA-CUA-TOI cho VOD RANKED Valorant (2026-07-02).

Vi sao ton tai: RANKED khac DM — chet la NGOI XEM dong doi (spectate) toi het vong.
HUD spectate hien HP/ammo/abilities cua NGUOI DUOC XEM y het HUD song -> death_screen.py
(dem pixel trang HP/ammo) KHONG phan biet duoc -> aim cua DONG DOI leak vao metric cua minh.

Chu ky nhan dang (do tu frame that 1920x1080 VN-client 2026-07-02):
  SPECTATE : text trang "DOI NGUOI CHOI" + portrait goc duoi-trai — CHI co khi dang xem
             nguoi khac, vi tri co dinh, ton tai suot doan spectate.
  DEATH    : banner "BI HA GUC BOI <agent>" (panel toi, header trang) + thanh DO ten killer
             goc tren-phai — moc CHET chinh xac, dung lam SEED.
  BUY      : chu lon "GIAI DOAN MUA DO" tren-giua — mua do dau vong (click = menu, khong
             phai aim) -> tach rieng khoi play.
  NON_PLAY : HUD tat/mo (menu setting, loading, end-screen, khoanh khac vua chet truoc khi
             spectate bat len) — dung whitecnt HP+ammo kieu death_screen.

CHONG-GION (bai hoc shot_classifier: template NCC bi nen ban-trong-suot lan -> DA DEP):
  KHONG dung template dong cung. TU-HIEU-CHUAN per-tape:
    1) Bat death-event bang banner (header-trang + thanh-do — nen PANEL TOI nen whitecnt sach).
    2) Frame [death+2s, death+8s] co HUD = CHAC CHAN spectate -> harvest mask glyph
       "DOI NGUOI CHOI" tu CHINH tape (majority-vote) = reference.
    3) Classify moi frame bang IoU(mask, reference) — nen sang/toi thay doi khong lam gay
       vi glyph trang co-dinh con nen thi bi mean-shift loai qua nguong bright.
  BUY: prefilter dem-trang ROI chu lon -> OCR BATCH tesseract (full path, PYTHONUTF8=1)
       -> fuzzy 'MUA'/'GIAI'/'DOAN' sau khi bo dau. OCR chi chay tren ung vien (~re).

Xuat (--out):
  state_timeline.csv   t,hp_w,ammo_w,death_hdr,death_red,spec_iou,buy,state
  play_windows.json    [[t0,t1],...]  = PHA-CUA-TOI (song, trong vong, khong buy/menu)
  gate_windows.json    [[t0,t1],...]  = phan bu (spectate+buy+non_play) -> loc click/shot
  death_windows.json   [[t0,t1],...]  = schema death_screen (drop-in cho pipeline cu)
                       (o day = moi doan not-my-play GIAP death; buy dau-vong tach rieng)
  death_events.json    [{"t":..., "killer":...}] killer = OCR best-effort (co the None)
  dead_dense.txt       chuoi moc phay-cach de dan vao yolo_dx --dead (trick phu kin window
                       dai bang moc lap moi --respawn s; yolo_dx KHONG sua — chu quyen tool)
  summary.json         dem state + thoi luong + so death + healthcheck
  qa/boundary_XXX.png  strip 5 frame quanh moi transition (eye-audit)

Vi du:
  $env:PYTHONUTF8=1; & D:\\AIM\\.venv\\Scripts\\python.exe D:\\AIM\\tools\\spectate_gate.py `
     --video "D:\\AIM\\VOD RANKED\\2026-07-02 21-31-08.mp4" --out D:\\AIM\\outputs\\ranked\\m1_gate --qa

Deterministic, zero-LLM. Nguong do tu tape 2026-07-02; doi HUD-scale/resolution -> can re-calib
(tool tu-hieu-chuan glyph nen chiu duoc doi MAP/agent/skin; KHONG chiu duoc doi HUD layout).
"""
import argparse, csv, json, os, subprocess, sys, tempfile, unicodedata

TESS = r"C:\Program Files\Tesseract-OCR\tesseract.exe"

# ROI he-so [x0,y0,x1,y1] tren khung 1920x1080 (normalized -> chiu moi res cung ti le)
ROI_HP        = (0.28, 0.90, 0.37, 0.97)    # y het death_screen.py
ROI_AMMO      = (0.63, 0.90, 0.73, 0.97)
ROI_SWITCHER  = (0.078, 0.783, 0.158, 0.813) # "< o > DOI NGUOI CHOI" (text trang nho)
ROI_DEATH_HDR = (0.787, 0.270, 0.992, 0.340) # "BI HA GUC BOI <AGENT>" — panel TROI DOC giua
ROI_DEATH_RED = (0.787, 0.385, 0.992, 0.458) # cac lan chet (do content stack) -> ROI RONG
ROI_BUY       = (0.385, 0.165, 0.615, 0.220) # "GIAI DOAN MUA DO" chu lon


def _roi(img, r):
    H, W = img.shape[:2]
    return img[int(r[1]*H):int(r[3]*H), int(r[0]*W):int(r[2]*W)]


def whitecnt(img, r, thr=180):
    c = _roi(img, r)
    return int(((c[:, :, 0] > thr) & (c[:, :, 1] > thr) & (c[:, :, 2] > thr)).sum())


def red_strip_rows(img, r):
    """Dem so HANG ngang ma >=70% pixel do-bao-hoa — thanh killer = dai do DAC ngang ~22px.
    Chong false-positive tu the-gioi do (Reyna ult tint) tot hon dem-pixel tho."""
    c = _roi(img, r)  # BGR
    red = (c[:, :, 2] > 150) & (c[:, :, 1] < 110) & (c[:, :, 0] < 110)
    return int((red.mean(axis=1) >= 0.70).sum())


def brightmask(img, r, thr=195):
    import numpy as np
    c = _roi(img, r)
    return ((c[:, :, 0] > thr) & (c[:, :, 1] > thr) & (c[:, :, 2] > thr)).astype(np.uint8)


def iou(a, b):
    inter = int((a & b).sum()); union = int((a | b).sum())
    return inter / union if union else 0.0


def strip_dau(s):
    s = unicodedata.normalize("NFD", s)
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return s.replace("đ", "d").replace("Đ", "D").upper()


def ocr_batch(crops, psm=6):
    """OCR mot list anh nho -> list text (xep doc, cach separator den). Batch de khoi tra
    ~150ms startup tesseract cho TUNG frame. Tra [''] neu tesseract vang."""
    import numpy as np, cv2
    if not crops:
        return []
    if not os.path.exists(TESS):
        return [""] * len(crops)
    SEP = 22
    W = max(c.shape[1] for c in crops)
    rows, ys = [], []
    y = 0
    for c in crops:
        pad = np.zeros((c.shape[0], W - c.shape[1]), np.uint8)
        rows.append(np.hstack([c, pad])); ys.append((y, y + c.shape[0])); y += c.shape[0]
        rows.append(np.zeros((SEP, W), np.uint8)); y += SEP
    stack = np.vstack(rows)
    stack = cv2.resize(stack, (W * 2, stack.shape[0] * 2), interpolation=cv2.INTER_CUBIC)
    tmp = tempfile.mktemp(suffix=".png"); cv2.imwrite(tmp, stack)
    try:
        # -l eng: may nay KHONG co vie.traineddata (check 07-02) — eng doc duoc caps-VN mat dau,
        # fuzzy strip_dau phia tren da tinh truoc chuyen nay
        r = subprocess.run([TESS, tmp, "stdout", "--psm", str(psm), "-l", "eng"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        lines = [l.strip() for l in (r.stdout or "").splitlines() if l.strip()]
    except Exception:
        lines = []
    finally:
        try: os.remove(tmp)
        except OSError: pass
    # map tho: so dong ocr ~ so crop (moi crop 1 dong text); neu lech thi join het cho fuzzy
    if len(lines) == len(crops):
        return lines
    return [" ".join(lines)] * len(crops)


def grab_frame(video, t):
    """Frame CHINH XAC tai t giay bang ffmpeg -ss (input-seek + decode-forward).
    cv2 CAP_PROP_POS_MSEC tren VOD OBS (keyframe thua ~8s) SNAP VE KEYFRAME -> sai toi ±4-8s
    (phat hien 07-02: QA strip 2 phia giong het nhau, killer-OCR grab nham frame)."""
    import cv2
    tmp = tempfile.mktemp(suffix=".png")
    try:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, t):.3f}",
                        "-i", video, "-frames:v", "1", tmp],
                       capture_output=True, timeout=60)
        return cv2.imread(tmp)
    except Exception:
        return None
    finally:
        try: os.remove(tmp)
        except OSError: pass


def segments(times, flags):
    """[(t0,t1)] cac run flag=True."""
    out, i, n = [], 0, len(flags)
    while i < n:
        if flags[i]:
            j = i
            while j + 1 < n and flags[j + 1]:
                j += 1
            out.append([times[i], times[j]]); i = j + 1
        else:
            i += 1
    return out


def merge_gaps(wins, gap):
    if not wins:
        return []
    out = [list(wins[0])]
    for w in wins[1:]:
        if w[0] - out[-1][1] <= gap:
            out[-1][1] = max(out[-1][1], w[1])
        else:
            out.append(list(w))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--fps", type=float, default=2.0, help="tan so lay mau pass-1 (Hz)")
    ap.add_argument("--hud-thr", type=float, default=300, help="whitecnt hp/ammo < thr ca hai = HUD tat")
    ap.add_argument("--spec-iou", type=float, default=0.45, help="IoU mask switcher >= nguong = spectate")
    ap.add_argument("--death-hdr-min", type=int, default=15, help="whitecnt header banner chet (chu mo — nguong thap, co hau-kiem)")
    ap.add_argument("--death-red-min", type=int, default=8, help="so hang-do-dac toi thieu cua thanh killer")
    ap.add_argument("--buy-white-min", type=int, default=1500, help="prefilter whitecnt ROI buy truoc OCR")
    ap.add_argument("--min-dur", type=float, default=1.0, help="segment ngan hon = absorb")
    ap.add_argument("--merge-gap", type=float, default=1.5, help="gop cung-state cach < gap")
    ap.add_argument("--pad-pre", type=float, default=0.15, help="pad dau gate-window (nho — khoi cat oan phat song truoc chet)")
    ap.add_argument("--pad-post", type=float, default=0.3)
    ap.add_argument("--respawn-step", type=float, default=3.0, help="buoc moc dead_dense.txt cho yolo_dx --dead")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float, default=0.0)
    ap.add_argument("--no-ocr", action="store_true", help="tat OCR (buy detect = prefilter-only, killer=None)")
    ap.add_argument("--qa", action="store_true", help="render strip boundary cho eye-audit")
    ap.add_argument("--reuse", action="store_true", help="dung lai features.npz neu co (iterate nguong khoi decode lai)")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    import numpy as np, cv2

    cap = cv2.VideoCapture(a.video)
    fps_v = cap.get(cv2.CAP_PROP_FPS) or 30.0
    dur = cap.get(cv2.CAP_PROP_FRAME_COUNT) / fps_v if fps_v else 0
    t_end = a.end if a.end > 0 else dur
    step_f = max(1, round(fps_v / a.fps))
    cap.release()

    cache_p = os.path.join(a.out, "features.npz")
    if a.reuse and os.path.exists(cache_p):
        z = np.load(cache_p)
        T = z["T"].tolist(); HPW = z["HPW"].tolist(); AMW = z["AMW"].tolist()
        DHD = z["DHD"].tolist(); DRD = z["DRD"].tolist()
        _swm = z["SWM"]                      # nap MOT lan (NpzFile lazy — index = re-read moi vong)
        SWM = [_swm[i] for i in range(_swm.shape[0])]
        BUYW = z["BUYW"].tolist()
        if "BUYIDX" in z:
            _bimg = z["BUYIMG"]   # nap MOT lan (NpzFile lazy — index truc tiep = re-read moi vong)
            BUYCROP = {int(k): _bimg[j] for j, k in enumerate(z["BUYIDX"].tolist())}
        else:
            BUYCROP = {}
        print(f"reuse features.npz: {len(T)} frame")
    else:
        # ---------- PASS 1: quet dac-trung ----------
        cap = cv2.VideoCapture(a.video)
        T, HPW, AMW, DHD, DRD = [], [], [], [], []
        SWM, BUYW, BUYCROP = [], [], {}
        idx = -1
        while True:
            if not cap.grab():
                break
            idx += 1
            t = idx / fps_v
            if t < a.start:
                continue
            if t > t_end:
                break
            if idx % step_f != 0:
                continue
            ok, fr = cap.retrieve()
            if not ok or fr is None:
                continue
            T.append(round(t, 3))
            HPW.append(whitecnt(fr, ROI_HP)); AMW.append(whitecnt(fr, ROI_AMMO))
            DHD.append(whitecnt(fr, ROI_DEATH_HDR)); DRD.append(red_strip_rows(fr, ROI_DEATH_RED))
            SWM.append(np.packbits(brightmask(fr, ROI_SWITCHER)))
            bw = whitecnt(fr, ROI_BUY, thr=200)
            BUYW.append(bw)
            if bw >= a.buy_white_min:
                g = cv2.cvtColor(_roi(fr, ROI_BUY), cv2.COLOR_BGR2GRAY)
                BUYCROP[len(T) - 1] = g
        cap.release()
        if T:
            kw = dict(T=np.array(T), HPW=np.array(HPW), AMW=np.array(AMW), DHD=np.array(DHD),
                      DRD=np.array(DRD), SWM=np.stack(SWM), BUYW=np.array(BUYW))
            if BUYCROP:
                kw["BUYIDX"] = np.array(sorted(BUYCROP.keys()))
                kw["BUYIMG"] = np.stack([BUYCROP[k] for k in sorted(BUYCROP.keys())])
            np.savez_compressed(cache_p, **kw)
    n = len(T)
    if n == 0:
        print("KHONG doc duoc frame nao — check --video/--start/--end"); sys.exit(2)

    # shape mask goc de unpack
    H0 = int(ROI_SWITCHER[3] * 1080) - int(ROI_SWITCHER[1] * 1080)
    W0 = int(ROI_SWITCHER[2] * 1920) - int(ROI_SWITCHER[0] * 1920)
    # dung kich thuoc THAT tu video (co the khac 1080p)
    cap2 = cv2.VideoCapture(a.video); ok, fr0 = cap2.read(); cap2.release()
    if ok and fr0 is not None:
        mh = _roi(fr0, ROI_SWITCHER).shape
        H0, W0 = mh[0], mh[1]
    nbits = H0 * W0

    def unpack(pb):
        return np.unpackbits(pb)[:nbits].reshape(H0, W0)

    hud_on = [(HPW[i] >= a.hud_thr or AMW[i] >= a.hud_thr) for i in range(n)]

    # ---------- DEATH EVENTS (seed) ----------
    death_flag = [(DHD[i] >= a.death_hdr_min and DRD[i] >= a.death_red_min) for i in range(n)]
    death_evs = []
    for i in range(n):
        if death_flag[i] and (i == 0 or not death_flag[i - 1]):
            # onset; gop event cach <6s (banner nhay do report toggle)
            if death_evs and T[i] - death_evs[-1] < 6.0:
                continue
            death_evs.append(T[i])

    # ---------- REFERENCE MASK switcher (tu-hieu-chuan) ----------
    # Seed contamination THUC TE (do tape m1 07-02): banner-vong (kill-report cua minh,
    # chet-cua-dong-doi-dang-duoc-xem) lot vao death_evs -> ~50% seed KHONG co glyph ->
    # majority-vote 0px. Chong: chi nhan seed co popcount mask co GLYPH (~340px do that,
    # nhan [120,900]) — frame song mask ~0px bi loai truoc khi vote.
    seed_idx = []
    for dt in death_evs:
        for i in range(n):
            if dt + 2.0 <= T[i] <= dt + 8.0 and hud_on[i]:
                pc = int(unpack(SWM[i]).sum())
                if 120 <= pc <= 900:
                    seed_idx.append(i)
    ref = None; seed_note = ""
    if len(seed_idx) >= 6:
        stackm = np.stack([unpack(SWM[i]) for i in seed_idx])
        ref = (stackm.mean(0) >= 0.5).astype(np.uint8)
        if int(ref.sum()) < 40:   # glyph qua mong = seed van ban
            seed_note = f"ref mask qua mong ({int(ref.sum())}px)"; ref = None
    else:
        seed_note = f"chi {len(seed_idx)} seed-frame dat popcount-glyph (<6)"
    if ref is None:
        print(f"CANH BAO: khong du seed tu death-banner ({seed_note}) — spectate detect = TAT, "
              f"gate chi con NON_PLAY/BUY. Kiem tra death-banner ROI/nguong.")
    med_iou = None
    if ref is not None:
        seed_ious = sorted(iou(unpack(SWM[i]), ref) for i in seed_idx)
        med_iou = seed_ious[len(seed_ious) // 2]

    # ---------- BUY (prefilter + OCR fuzzy) ----------
    buy_flag = [False] * n
    cand = sorted(BUYCROP.keys())
    if cand and not a.no_ocr:
        BATCH = 80
        for b0 in range(0, len(cand), BATCH):
            ids = cand[b0:b0 + BATCH]
            texts = ocr_batch([BUYCROP[i] for i in ids])
            for i, tx in zip(ids, texts):
                s = strip_dau(tx)
                # >=2 token that su ("MUA" don le = qua long: OCR nhieu trang/texture match bay
                # -> false-BUY giua combat, cat oan 4s truoc cai chet — bug tim thay m1 t=51-55)
                tok = ("GIAI" in s) + ("DOAN" in s) + ("MUA DO" in s or " MUA" in s or s.startswith("MUA"))
                if tok >= 2:
                    buy_flag[i] = True
    elif cand:
        for i in cand:
            buy_flag[i] = True   # no-ocr: tin prefilter (kem chinh xac hon)

    # ---------- SPECTATE score ----------
    spec_iou_v = [0.0] * n
    if ref is not None:
        for i in range(n):
            spec_iou_v[i] = round(iou(unpack(SWM[i]), ref), 3)
    spec_flag = [v >= a.spec_iou for v in spec_iou_v]

    # (banner onsets GIU RAW o day — kill-banner cua minh + chet-cua-dong-doi-dang-xem lan vao,
    #  heuristic event-level KHONG go noi [thu 07-02: prune nham chet that 529/539, giu cum ao
    #  110/116 vi switcher render tre 1-2s sau HUD-spectate]. Chet-CUA-TOI xac dinh CAU TRUC
    #  o duoi: gate-window co SPECTATE som — banner chi tinh chinh moc + ten killer.)

    # buy BRIDGE (hai-phia): OCR nhap nhay per-frame -> chi lap GIUA hai hit cach <=6s
    # (mot hit le loi KHONG loang — dilation mot-phia cu tung cat oan combat truoc cai chet).
    # + noi mep 1s moi dau (bu sampling 2fps).
    buy_d = list(buy_flag)
    hit_ts = [T[i] for i in range(n) if buy_flag[i]]
    if hit_ts:
        import bisect
        for i in range(n):
            if buy_d[i] or not hud_on[i] or spec_flag[i]:
                continue
            j = bisect.bisect_left(hit_ts, T[i])
            nxt = hit_ts[j] - T[i] if j < len(hit_ts) else 1e9
            prv = T[i] - hit_ts[j - 1] if j > 0 else 1e9
            if (nxt + prv <= 6.0) or nxt <= 1.0 or prv <= 1.0:   # giua 2 hit / sat mep
                buy_d[i] = True
    buy_flag = buy_d

    # ---------- STATE per frame (uu tien: NON_PLAY > SPECTATE > BUY > PLAY) ----------
    ST = []
    for i in range(n):
        if not hud_on[i]:
            ST.append("NON_PLAY")
        elif spec_flag[i]:
            ST.append("SPECTATE")
        elif buy_flag[i]:
            ST.append("BUY")
        else:
            ST.append("PLAY")
    # median-3 smoothing (chong flicker 1-mau)
    for i in range(1, n - 1):
        if ST[i - 1] == ST[i + 1] != ST[i]:
            ST[i] = ST[i - 1]

    # HAP THU PLAY-NGAN (round-end cam / respawn-truoc-buy / khoanh khac UI):
    # run PLAY <=8s ma hai ben deu KHONG-PHAI-PLAY -> doi thanh state ben PHAI
    # (thuong la BUY: respawn dung truoc buy-banner; hoac NON_PLAY: round-end slate).
    # Mang song that ngan nhat quan sat duoc (song->chet) co BUY ben trai + SPECTATE ben phai
    # -> van bi hap thu NEU <=8s?? KHONG: rule chi ap khi ca 2 ben la khong-PLAY VA ben trai
    # KHONG phai BUY (song-tu-buy-ra = play that).
    i = 0
    while i < n:
        if ST[i] == "PLAY":
            j = i
            while j + 1 < n and ST[j + 1] == "PLAY":
                j += 1
            run_len = T[j] - T[i]
            left = ST[i - 1] if i > 0 else None
            right = ST[j + 1] if j + 1 < n else None
            if (run_len <= 8.0 and left in ("SPECTATE", "NON_PLAY") and
                    right in ("SPECTATE", "NON_PLAY", "BUY")):
                for k in range(i, j + 1):
                    ST[k] = right
            i = j + 1
        else:
            i += 1

    # ---------- windows ----------
    def wins_of(state):
        w = segments(T, [s == state for s in ST])
        w = merge_gaps(w, a.merge_gap)
        return [x for x in w if x[1] - x[0] >= a.min_dur or state != "PLAY"]

    play_w = wins_of("PLAY")
    # not-play = complement cua play_w tren [T0,Tend] (moi thu khac deu gate)
    gate_w = []
    cur = T[0]
    for w in play_w:
        if w[0] - cur > 0.01:
            gate_w.append([cur, w[0]])
        cur = w[1]
    if t_end - cur > 0.01:
        gate_w.append([cur, min(t_end, T[-1])])
    # pad bat-doi-xung roi re-merge
    gate_w = merge_gaps([[max(0, w0 - a.pad_pre), w1 + a.pad_post] for w0, w1 in gate_w], 0.05)
    # play = complement sau pad (dong bo 2 file)
    play_final = []
    cur = 0.0
    for w in gate_w:
        if w[0] - cur >= a.min_dur:
            play_final.append([round(cur, 3), round(w[0], 3)])
        cur = w[1]
    if (t_end - cur) >= a.min_dur:
        play_final.append([round(cur, 3), round(t_end, 3)])
    gate_w = [[round(x, 3), round(y, 3)] for x, y in gate_w]

    spec_w = merge_gaps(segments(T, [s == "SPECTATE" for s in ST]), a.merge_gap)
    buy_w = merge_gaps(segments(T, [s == "BUY" for s in ST]), a.merge_gap)
    nonp_w = merge_gaps(segments(T, [s == "NON_PLAY" for s in ST]), a.merge_gap)

    # ---------- CHET-CUA-TOI (dinh nghia CAU TRUC, khong tin banner don le) ----------
    # gate window W = cai chet cua TOI khi chua >=2s SPECTATE (chet ranked -> ngoi xem toi het
    # vong). Banner "BI HA GUC" chi de TINH CHINH moc chet (w0 la moc roi-khoi-play, banner
    # co the som/muon vai giay) + ten killer. Buy-window/menu: khong spectate -> khong tinh.
    # Biet truoc: chet SAT round-end (spectate <2s) se SOT — doc n_death vs scoreboard de bat.
    death_w, my_deaths = [], []
    for w in gate_w:
        inw = [i for i in range(n) if w[0] <= T[i] <= w[1]]
        spec_s = sum(1 for i in inw if spec_flag[i]) / max(a.fps, 0.1)
        if spec_s >= 2.0:
            ban = sorted(dt for dt in death_evs if w[0] - 3.0 <= dt <= w[0] + 8.0)
            death_w.append(w)
            my_deaths.append(ban[0] if ban else w[0])
    death_evs = sorted(set(my_deaths))

    # ---------- killer OCR (best-effort) — doc THANH DO (chu trang/nen do, contrast cao;
    # header trang thi qua mo, OCR trang tron — test 07-02) ----------
    killers = [None] * len(death_evs)
    if death_evs and not a.no_ocr and os.path.exists(TESS):
        crops = []
        for dt in death_evs:
            # banner truot vao ~1-3s sau moc chet — lay frame DAU TIEN co death_flag that
            t_ocr = dt + 1.5
            for i in range(n):
                if dt <= T[i] <= dt + 10.0 and death_flag[i]:
                    t_ocr = T[i] + 0.3
                    break
            fr = grab_frame(a.video, t_ocr)
            band = None
            if fr is not None:
                c = _roi(fr, ROI_DEATH_RED)
                red = (c[:, :, 2] > 150) & (c[:, :, 1] < 110) & (c[:, :, 0] < 110)
                rows = np.where(red.mean(axis=1) >= 0.5)[0]
                if len(rows) >= 5:
                    band = cv2.cvtColor(c[max(0, rows[0] - 3):rows[-1] + 4], cv2.COLOR_BGR2GRAY)
                    # pre-scale x2 (ocr_batch chi x2 — text nho can net x4 moi doc duoc, test 07-02)
                    band = cv2.resize(band, (band.shape[1] * 2, band.shape[0] * 2),
                                      interpolation=cv2.INTER_CUBIC)
            crops.append(band if band is not None else np.zeros((12, 40), np.uint8))
        # OCR TUNG band rieng (n_death ~14-20 call = re; batch-stack hay lech dong -> None het)
        for k, band in enumerate(crops):
            tx = ocr_batch([band], psm=7)[0]
            s = strip_dau(tx).strip(" .:|-")
            alnum = sum(1 for c in s if c.isalnum() or c == " ") / len(s) if s else 0
            killers[k] = s if (2 <= len(s) <= 40 and alnum >= 0.75) else None

    # ---------- xuat ----------
    with open(os.path.join(a.out, "state_timeline.csv"), "w", newline="", encoding="utf-8") as f:
        wcsv = csv.writer(f)
        wcsv.writerow(["t", "hp_w", "ammo_w", "death_hdr", "death_red", "spec_iou", "buy", "state"])
        for i in range(n):
            wcsv.writerow([T[i], HPW[i], AMW[i], DHD[i], DRD[i], spec_iou_v[i], int(buy_flag[i]), ST[i]])
    for name, obj in [("play_windows.json", play_final), ("gate_windows.json", gate_w),
                      ("death_windows.json", death_w), ("spectate_windows.json", spec_w),
                      ("buy_windows.json", buy_w), ("nonplay_windows.json", nonp_w)]:
        with open(os.path.join(a.out, name), "w") as f:
            json.dump(obj, f)
    with open(os.path.join(a.out, "death_events.json"), "w", encoding="utf-8") as f:
        json.dump([{"t": t, "killer": k} for t, k in zip(death_evs, killers)], f, ensure_ascii=False)
    dense = []
    for w0, w1 in gate_w:
        x = w0
        while x < w1:
            dense.append(round(x, 2)); x += a.respawn_step
    with open(os.path.join(a.out, "dead_dense.txt"), "w") as f:
        f.write(",".join(str(x) for x in dense))

    tot = lambda ws: round(sum(w1 - w0 for w0, w1 in ws), 1)
    summ = {"video": a.video, "dur_s": round(dur, 1), "sample_fps": a.fps, "n_frames": n,
            "n_death_events": len(death_evs), "death_events": [round(x, 1) for x in death_evs],
            "killers": killers,
            "ref_mask_px": int(ref.sum()) if ref is not None else 0,
            "ref_seed_frames": len(seed_idx), "ref_seed_median_iou": med_iou,
            "play_s": tot(play_final), "gate_s": tot(gate_w), "spectate_s": tot(spec_w),
            "buy_s": tot(buy_w), "nonplay_s": tot(nonp_w),
            "n_play_windows": len(play_final), "n_gate_windows": len(gate_w),
            "healthcheck": {
                "spectate_detect_on": ref is not None,
                "note": seed_note or "ok",
                "play+gate≈dur": abs(tot(play_final) + tot(gate_w) - (t_end - 0)) < 30}}
    with open(os.path.join(a.out, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summ, f, ensure_ascii=False, indent=1)

    # ---------- QA strips ----------
    if a.qa:
        qd = os.path.join(a.out, "qa"); os.makedirs(qd, exist_ok=True)
        for f in os.listdir(qd):            # don strip cu (rerun doi boundary -> ten khac, dong rac)
            if f.startswith("boundary_") and f.endswith(".png"):
                os.remove(os.path.join(qd, f))
        bounds = sorted({w[0] for w in gate_w} | {w[1] for w in gate_w})
        # tile ±2.5s de thay ro trang thai 2 phia (switcher spectate hien ~2-4s sau chet)
        for bi, bt in enumerate(bounds):
            tiles = []
            for dt in (-2.5, -1.0, 0.0, 1.0, 2.5):
                fr = grab_frame(a.video, bt + dt)      # ffmpeg -ss: seek CHINH XAC (xem docstring)
                if fr is None:
                    fr = np.zeros((1080, 1920, 3), np.uint8)
                fr = cv2.resize(fr, (480, 270))
                cv2.putText(fr, f"{bt + dt:8.1f}s", (6, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.55,
                            (0, 255, 255) if dt == 0 else (255, 255, 255), 1)
                tiles.append(fr)
            cv2.imwrite(os.path.join(qd, f"boundary_{bi:03d}_{bt:.0f}s.png"), np.hstack(tiles))

    print(json.dumps(summ, ensure_ascii=False, indent=1))
    print(f"-> {a.out}")


if __name__ == "__main__":
    main()
