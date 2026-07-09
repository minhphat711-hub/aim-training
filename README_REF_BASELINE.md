# ref_baseline.py — Hạ tầng baseline tham chiếu (VIDEO-ONLY)

Đo các con số **khách quan, thuần-video** từ một VOD Deathmatch tham chiếu (ví dụ stream/VOD
của một Radiant Guardian DM) để làm **mốc so sánh** với tape của Phát. "Video-only" nghĩa là:
VOD người khác **không có** telemetry chuột (MouseTester), nên tool **KHÔNG** đo dx@shot,
phát-đầu-giết%, hay hand-speed — chỉ đo những gì bản thân video nói ra.

## Nó đo gì

| Metric | Ý nghĩa | Nguồn |
|---|---|---|
| `deaths` | số lần chết | `death_screen.py` (vắng HUD-sống, không OCR) |
| `kills` | số kill-mark | `kill_mark.py` chạy theo lát 30s (không `--mouse`) |
| `K/D` | kills / deaths | tính |
| `trade%` | tỉ lệ kill có một death bắt-đầu ≤2s **ngay sau** (bị trade lại) | tính |
| `re-death<6s` | số lần chết lại trong <6s kể từ lần chết trước | tính |
| `K/D rhythm/phút` | nhịp kill-death từng phút | tính |
| `death-rate H1 vs H2` | mật độ chết nửa-đầu vs nửa-sau tape (tụt sức về cuối?) | tính |
| YOLO placement | (nếu `--onnx`) tâm-màn cách hộp-địch tại frame mỗi kill → nhãn directional (head/chest/body/off + left/right/high/low) | `onnxruntime` + `best.onnx` |

> **Cảnh báo diễn giải**: YOLO placement đo tâm-màn ở đâu trên người địch **lúc kill-mark hiện**,
> KHÔNG phải lúc bóp phát-đầu-tiên (video-only không có telemetry chuột để xác định phát-opener).
> Đây là hạ-tầng số — **KHÔNG verdict/coaching**, chỉ số + nhãn directional thô.

## Chạy

```bash
# PYTHONUTF8=1 bắt buộc (tool in ký-tự có dấu trên Windows)
PYTHONUTF8=1 D:/AIM/.venv/Scripts/python.exe ref_baseline.py \
    --video "D:/AIM/vod ref/<ten-vod>.mp4" \
    --label guardian_ref1 \
    --onnx D:/AIM/best.onnx \
    --out D:/AIM/outputs/ref/
```

Xuất `REF_<label>.md` + `REF_<label>.json` vào `--out` (mặc định `D:/AIM/outputs/ref/`),
kèm frame mỗi kill trong `kill_frames/` và log `REF_<label>_run.log`.

Cờ hữu ích: `--start/--end` (giới hạn đoạn), `--slice-s` (độ dài lát kill_mark, mặc định 30s),
`--trade-s` / `--redeath-s` (cửa-sổ), `--head-frac` (ước-lượng đỉnh-đầu cho dx@head).

### Self-test

```bash
PYTHONUTF8=1 D:/AIM/.venv/Scripts/python.exe ref_baseline.py --selftest
```

Chạy trên tape74 (`D:/AIM/vod dm/2026-06-29 13-41-32.mp4`, label `selftest_t74`) và đối chiếu
sanity với ground-truth eye-audit đã biết: **deaths≈25, kills≈14, trade ≈3 pha**.

## Lấy VOD tham chiếu ở đâu (KHÔNG vi phạm ToS)

**Cách an toàn khuyến nghị**: dùng OBS ghi lại màn hình khi đang **xem trực tiếp** một stream/VOD
DM của một Guardian rank cao (Radiant/Immortal) trên nền tảng của họ — bạn lưu bản-ghi cục-bộ của
buổi xem của chính mình. **KHÔNG** hướng dẫn tải trực tiếp video của người khác bằng công cụ
download vi phạm điều-khoản dịch-vụ nền-tảng.

- Ghi ở cùng độ phân giải / layout HUD Valorant chuẩn (ROI HUD của `death_screen.py` được canh
  cho layout mặc định 16:9). Layout lệch → deaths có thể lệch; chỉnh `--hp-roi` / `--ammo-roi`
  của death_screen nếu cần (xem `skills/flick-path/scripts/death_screen.py`).
- Ưu tiên clip DM thuần (không overlay che góc dưới-trái HP / dưới-phải ammo, không facecam đè
  killfeed/banner).

### Kênh / từ khoá YouTube ứng viên (UNVERIFIED — tự kiểm chứng trước khi dùng)

> Danh sách dưới là **gợi ý chưa xác minh** để Phát tự tìm; tôi không truy cập web trong phiên này.
> Kiểm tra từng kênh còn hoạt động, có DM Valorant rank cao, layout HUD sạch trước khi ghi.

- Từ khoá tìm: `"Valorant Radiant deathmatch"`, `"Valorant DM warmup radiant no commentary"`,
  `"Valorant aim deathmatch immortal gameplay"`, `"valorant guardian only deathmatch"`.
- Loại kênh ứng viên (UNVERIFIED): pro/streamer aim-focused (ví dụ nhóm hay đăng DM warmup),
  kênh tổng-hợp radiant gameplay no-commentary, kênh coaching Valorant hay dùng clip DM làm ví dụ.

*(Nếu môi trường có WebSearch, thay danh sách này bằng 3–5 kênh/URL đã xác minh; cho tới lúc đó
để nguyên nhãn UNVERIFIED.)*

## Ràng buộc / giới hạn đã biết

- **Video-only**: không dx@shot, không phát-đầu-giết%, không hand-speed (cần MouseTester của
  chính người chơi → không tồn tại cho VOD tham chiếu). Đây là thiết-kế, không phải thiếu-sót.
- `kill_mark` chạy **không `--mouse`** → mỗi kill có `hand_speed=None`; kill vẫn banner-confirmed
  (bracket-xanh + banner "SINGLE KILL"), chỉ mất cột tốc-tay.
- `death_screen` ROI HUD canh cho layout Valorant mặc định; VOD layout khác → chỉnh ROI.
- Placement directional chỉ tính trên kill **detect được hộp-địch**; `no_detection` → flag,
  KHÔNG nội-suy (chống bịa).
