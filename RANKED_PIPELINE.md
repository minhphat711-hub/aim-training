# RANKED PIPELINE v1 (2026-07-02) — phân tích raw-aim RANKED có bộ lọc PHA-CỦA-TÔI

> **PHÂN VAI (y khuôn DM/AimLab — docs/HAI_SESSION.md có prompt dán sẵn):**
> **THỢ = Opus 4.8 ultracode** — chạy TOÀN BỘ file này (gate → sync → extraction → positioning →
> khai-thác weapon_split/lab_settled/shot_error) + eye-triage + marker AUTO + HANDOFF rồi DỪNG.
> **THẦY = Fable** — KHÔNG cầm tool đo, KHÔNG mở ảnh/video; chỉ đọc HANDOFF + DATA/QUANG →
> bài đọc (aim-coach-read) + kê bài (aim-error-transfer) + BAI_DOC/HO_SO. Thiếu số → ĐẶT HÀNG THỢ.
> Session mới không rõ vai → đọc docs/HAI_SESSION.md trước, file này là runbook kỹ-thuật của THỢ.

> Vì sao tồn tại: RANKED ≠ DM — chết là **ngồi xem đồng đội** (spectate) tới hết vòng.
> HUD spectate hiện HP/ammo/abilities của NGƯỜI-ĐƯỢC-XEM y hệt HUD sống → `death_screen.py`
> (đếm pixel HP/ammo) mù → aim đồng đội leak vào metric. Bộ lọc mới = `tools/spectate_gate.py`.
> Kèm theo: ranked có BUY PHASE (click mua đồ = không phải aim) + click ĐỔI-NGƯỜI-CHƠI khi
> đang spectate (click ≠ bắn) → mọi tầng ăn click PHẢI lọc qua gate trước.

## Điều kiện ghi (đã xác nhận trên 2 tape 2026-07-02)
- OBS 1080p/30fps (POC ranked-lite khuyến nghị 60fps NVENC — 30fps vẫn chạy được, kill_mark
  ±1 frame = ±33ms), audio STEREO (in-game Thiết lập loa = Stereo 2.0 ✓), KHÔNG overlay đè HUD.
- MouseTester v1.6.1 log song song (Phát tự quyết log trong ranked): 3200 DPI, in-game ~125Hz
  → CÙNG điều-kiện-125Hz với DM baseline, so sánh trực tiếp được.
- Overlay in-game "Độ Lệch Bắn" (Shooting Error °) + "FPS client" đang BẬT ở góc trên-phải
  → nguồn OCR native cho raw-aim (tool tương lai: shot_error harvester).
- FPS in-game thực đo từ overlay: ~228-284 → thu 30fps KHÔNG làm tuột hiệu suất game.

## Thứ tự chạy per tape (RANKED v1)
```powershell
$env:PYTHONUTF8=1; $PY = "D:\AIM\.venv\Scripts\python.exe"
$V = "D:\AIM\VOD RANKED\<tape>.mp4"; $M = "<mouse>.csv"; $OUT = "D:\AIM\outputs\ranked\<tape>"

# 0. BỘ LỌC PHA-CỦA-TÔI (video-only, chạy TRƯỚC mọi thứ — không cần offset)
& $PY D:\AIM\tools\spectate_gate.py --video $V --out "$OUT\gate" --qa
#    → play_windows.json (pha CỦA TÔI) · gate_windows.json (spectate+buy+menu → LOẠI)
#    → death_events.json (mốc chết + killer OCR) · dead_dense.txt (cho yolo_dx)
#    HEALTHCHECK: spectate_detect_on = true; n_death_events ≤ D scoreboard và SÓT ~20-25% là
#    BÌNH THƯỜNG (chết sát-round-end, spectate <2s — xem GIỚI HẠN dưới); n_death > D scoreboard
#    hoặc sót >40% mới là FAIL đáng điều tra.

# 1. SYNC chuột↔video: match% ranked TỤT MẠNH so DM (14-29% đo thật — crossfire + click câm
#    buy/spectate), KHÔNG khóa bằng audio-match, KHÔNG rẽ muzzle-flash.
& $PY D:\AIM\skills\fight-zones\scripts\fight_zones.py --mouse $M --video $V --out "$OUT\fz"
#    → offset đọc từ "$OUT\fz\fight_zones.json" (khối sync: offset + method + match%).
#    KHÓA offset = kill_mark frame-exact 2-3 kill (skill flick-path, gap ≤0.04s = LOCKED)
#    + corroborate (guardian tự-sync ±0.05 / duration CSV↔VOD lệch <1s / click rơi đúng play_windows).

# 2. NHÃN CLICK (đường D mới): DEAD = mọi click rơi trong gate_windows (spectate/buy/menu)
& $PY D:\AIM\skills\fight-zones\scripts\shot_classifier.py $M --video $V `
    --dead-windows "$OUT\gate\gate_windows.json" --offset <OFF> --out "$OUT\labels.json"

# 2b. SINH combat_shot_times_video.json (input BẮT BUỘC của bước 11+12 — mốc COMBAT giờ-video):
& $PY -c "import json; lab=json.load(open(r'$OUT\labels.json',encoding='utf-8')); json.dump(sorted(L['t_video'] for L in lab['labels'] if L['label']=='COMBAT'), open(r'$OUT\combat_shot_times_video.json','w'))"

# 3. ZONES chỉ COMBAT: fight_zones lại với --labels (hoặc lọc hotlist giao gate_windows)
& $PY D:\AIM\skills\fight-zones\scripts\fight_zones.py --mouse $M --video $V `
    --labels "$OUT\labels.json" --offset <OFF> --out "$OUT\fz2"

# 4. Tầng rẻ flick-path (first_shot/preaim/fire_consistency/duel_classify/mouse_lograte)
#    — chạy theo SKILL.md flick-path; MỌI danh sách shot đầu vào = COMBAT-only từ labels.json.

# 5. Kills: windowed_killmark (budget) → kills.txt → HẬU-LỌC kill ∉ gate_windows
#    (kill banner CHỈ có thể là của mình khi đang sống — lọc để chống false-positive lúc spectate).

# 6. guardian_duel --killtimes kills.txt  ⚠ ranked = Vandal/Phantom, KHÔNG phải Guardian:
#    one-tap-headshot calibration (kill=headshot) CHỈ đúng Vandal-tầm-gần/Guardian — đọc dè.

# 7. yolo_dx per-shot dx (dead-gate = dead_dense.txt phủ kín window dài — KHÔNG sửa yolo_dx):
& $PY D:\AIM\skills\yolo-dx\scripts\yolo_dx.py --video $V --mouse $M --offset <OFF> `
    --onnx D:\AIM\best.onnx --dead (Get-Content "$OUT\gate\dead_dense.txt") --respawn 3.0 --out "$OUT\yolo"

# 8. audit_render + flick_target_fuse + dossier_path như DM v3.4. ⚠ dossier_path --dead-windows
#    ăn "$OUT\gate\death_windows.json" (schema death_screen — CHỈ đoạn chết) — KHÔNG đưa
#    gate_windows.json (rộng, gồm cả buy → băng-chết vẽ sai).
# 9. aim-power: Wilson CI mọi proportion; pool tape ranked cùng def-sig. + aim_store ingest
#    (--tape ranked-m<N> --def-sig ranked-125hz-30fps-v1). + KDA/tỉ-số vòng: OCR/mắt end-screen
#    scoreboard (~15-40s trước hết VOD, ffmpeg -ss) → DATA §0.
#    QUY ƯỚC tape-id: ranked-m<số toàn cục tiếp theo> (m1,m2 = 07-02; tape mới = m3, m4...).
# 10. KHỐI POSITIONING (ranked-lite POC 07-02): death_events + kills + play_windows
#     → trade%/re-death/chết-câm%/K-D rhythm (video-native, không cần mouse).

# 11. KHAI-THÁC CHUẨN (07-03 — chạy mỗi run, mẫu tự cộng dồn):
& $PY D:\AIM\tools\weapon_split.py --video $V --mouse $M --offset <OFF> `
    --times "$OUT\combat_shot_times_video.json" --out "$OUT\weapon_split"
#     → settled-fire per-weapon/family (kiểm giả-thuyết vũ-khí-ép-confirm). ⚠ ~70% UNKNOWN
#     (flash che tên + súng scope GIẤU panel → detector SCOPED bù) → selection-bias mẫu
#     biết-tên: đọc CHIỀU, đừng đọc MỨC; ~4-5 tape mới đủ tách.
& $PY D:\AIM\tools\lab_settled.py --csv "<csv MouseTester lab CÙNG NGÀY nếu có>"
#     → cặp nhiệt-kế lab↔ranked CÙNG thước mouse-native (pre60_path<250). Phát hiện 07-03:
#     10/11 bài lab ≥81% (đa số 87-99.8%, trần-hoặc-gần-trần) vs ranked 19.8% → warmup không
#     chạm failure-mode; Amare Microshot elite (68.1%) = bài nhiệt-kế-phanh duy nhất tách hẳn.
#     ⛔ CẤM thay bằng settled_engine avro (90-100% lab-click, khác thước).
# 12. shot_error_ocr (hàng thô — semantics 2 số TREO tới khi Phát calib Range):
& $PY D:\AIM\tools\shot_error_ocr.py --video $V --times "$OUT\combat_shot_times_video.json" `
    --out "$OUT\shot_error"
```

## Luật đọc số RANKED (khác DM)
- **Mẫu số mọi metric = click COMBAT trong play_windows** — KHÔNG bao giờ đếm click
  buy/spectate (mua đồ + đổi-người-xem). `labels.json` đường D là nguồn nhãn duy nhất.
- Kill/death trong ranked có **trade/third-party THẬT** (5v5 có đồng đội) — positioning-block
  đọc được thẳng, không cần disclaimer DM-thổi-phồng như trước.
- Buy-phase tách riêng (`buy_windows.json`): click mua ≠ shot; nếu Phát tập-flick trong spawn
  lúc buy → mất mấy phát đó (chấp nhận — ghi deviation DATA §3).
- Def-sig đề xuất: `ranked-125hz-30fps-v1` (khác DM def-sig ở fps thu; mouse cùng 125Hz).

## spectate_gate — cơ chế + giới hạn
- Tự-hiệu-chuẩn per-tape: seed từ banner chết ("BỊ HẠ GỤC BỞI" header trắng + thanh đỏ killer,
  ROI RỘNG vì panel trôi dọc giữa các lần chết) → harvest glyph-mask "ĐỔI NGƯỜI CHƠI" từ chính
  tape (majority-vote) → classify IoU. KHÔNG template đóng cứng (bài học shot_classifier NCC).
- Hậu-kiểm: death event phải dẫn tới spectate/HUD-off trong 15s (chống false-positive màn đỏ
  Reyna ult / kill-banner của mình).
- State machine: NON_PLAY (HUD tắt: menu/loading/end/khoảnh khắc vừa chết) > SPECTATE (glyph)
  > BUY (prefilter trắng + OCR fuzzy "MUA/GIAI ĐOẠN") > PLAY. Median-3 smoothing + merge-gap.
- Đo thật 1080p VN-client 07-02: sw_px spectate 338-357 vs sống 0; IoU spec-spec 0.873,
  spec-alive 0.000; hp/ammo sống 749-1357 vs menu 0.
- GIỚI HẠN: đổi HUD-layout/scale/ngôn ngữ client = phải re-calib ROI. Đổi map/agent/skin = OK
  (tự-hiệu-chuẩn). Tape không có lần chết nào (hiếm) → không seed được → spectate detect tắt,
  tool BÁO trong summary.healthcheck (fail loud, không im lặng).
- GIỚI HẠN (đo thật 07-02): (a) chết SÁT round-end (spectate <2s vì round-end slate nuốt) →
  SÓT khỏi death_events (m1: 14/19) — GATING vẫn đúng (đoạn đó rơi vào NON_PLAY/BUY), chỉ
  death-list cho positioning là thiếu → đối chiếu KDA scoreboard, mắt bù khi cần. (b) killer
  OCR = best-effort THƯỜNG None (chữ trên thanh đỏ quá nhỏ/nén 30fps — đã thử ×4 upscale);
  cần tên killer → mắt đọc QA strip. (c) buy-banner biến mất vài giây TRƯỚC barrier-drop →
  đuôi buy phase có thể dán nhãn PLAY (vài giây đi bộ trong spawn, không có duel — nhiễu chấp
  nhận được, click hiếm). (d) round-end buffer khi CÒN SỐNG (3-5s đi lại sau khi vòng kết
  thúc) dính vào PLAY — không có duel thật ở đó, fight_zones sẽ không thấy tiếng súng khớp.
- ⚠ BUG HỌC ĐƯỢC: cv2 `CAP_PROP_POS_MSEC` trên VOD OBS (keyframe ~8s) SNAP VỀ KEYFRAME —
  mọi seek-chính-xác trong repo này phải dùng ffmpeg `-ss` (input-seek). spectate_gate +
  shot_error_ocr đã dùng grab_frame() chuẩn.

## File contract (out/gate/)
| File | Nghĩa | Ai ăn |
|---|---|---|
| `play_windows.json` | [[t0,t1]] pha CỦA TÔI (sống, trong vòng, không buy) | mọi metric aim |
| `gate_windows.json` | phần bù (spectate+buy+menu+loading) | shot_classifier --dead-windows |
| `death_windows.json` | schema death_screen (drop-in pipeline DM cũ) | tool cũ nào cần |
| `spectate_windows.json` / `buy_windows.json` / `nonplay_windows.json` | tách lớp | audit/debug |
| `death_events.json` | [{t, killer}] mốc chết + killer (OCR best-effort) | positioning block |
| `dead_dense.txt` | mốc phẩy-cách bước 3s phủ kín gate windows | yolo_dx --dead |
| `state_timeline.csv` | per-frame features + state | audit T1 |
| `qa/boundary_*.png` | strip 5-frame quanh mỗi transition | eye-audit |
