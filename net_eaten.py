# -*- coding: utf-8 -*-
"""net_eaten.py — MẠNG-ĂN-VIÊN: silent_live × ammo-HUD frame sạch (#9, 07-09).

Với MỖI click CÂM-SỐNG (bullets.csv dead_flag=="silent_live": audio 0-viên nhưng
KHÔNG trong cửa-chết), render 2 frame HUD-đạn tại (t_click-0.05) và (t_click+0.35)
rồi OCR ammo (tái dùng ammo_count.read_ammo/grab, KHÔNG sửa file đó). Phân loại:
  ammo GIẢM  (before>after)  → "fired"    = viên CÓ nổ, audio miss (comb câm)
  ammo ĐỨNG  (before==after) → "no_fire"  = click-KHÔNG-nổ (nghi mất gói / cò chết)
  frame KHÔNG SẠCH (OCR None một trong hai, hoặc after>before reload/misread)
                             → "unknown"  = CẤM đoán (luật ammo cũ: chỉ kết luận
                                            trên frame đạn-HUD sạch)

t_down_video trong bullets.csv ĐÃ là video-time (= mouse + offset, do bullet_audio
tính) → render THẲNG, KHÔNG cộng offset lần nữa.

Self-check t109: click t=327.296 phải ra "no_fire" (ammo 23->23, mắt Fable xác nhận).
"""
from __future__ import annotations
import argparse, csv, json, os, sys, tempfile

sys.path.insert(0, r"D:\AIM\tools")
from ammo_count import read_ammo, grab  # noqa: E402  (tái dùng, KHÔNG sửa)

PRE_S, POST_S = 0.05, 0.35  # spec: t_click-0.05 và t_click+0.35


def classify(before, after):
    if before is None or after is None:
        return "unknown"
    if before > after:
        return "fired"
    if before == after:
        return "no_fire"
    return "unknown"  # after > before = reload/misread giữa cửa → không kết luận


def load_silent_live(csv_path):
    """[(t_down_video, row)] các click dead_flag=='silent_live'."""
    out = []
    with open(csv_path, encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r.get("dead_flag", "").strip() == "silent_live":
                out.append((float(r["t_down_video"]), r))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True)
    ap.add_argument("--bullets", required=True, help="audio/bullets.csv")
    ap.add_argument("--out", required=True, help="net_eaten.json")
    args = ap.parse_args()

    clicks = load_silent_live(args.bullets)
    recs, n = [], {"fired": 0, "no_fire": 0, "unknown": 0}
    with tempfile.TemporaryDirectory() as td:
        for t_click, row in clicks:
            t_before, t_after = t_click - PRE_S, t_click + POST_S
            before = read_ammo(grab(args.video, t_before, td))
            after = read_ammo(grab(args.video, t_after, td))
            cls = classify(before, after)
            n[cls] += 1
            recs.append({
                "t_click_video": round(t_click, 3),
                "hold_ms": float(row.get("hold_ms", 0) or 0),
                "ammo_before": before,
                "ammo_after": after,
                "cls": cls,
            })

    out = {
        "rule": "chi ket luan tren frame dan-HUD SACH (luat ammo cu); else unknown (CAM doan).",
        "population": "bullets.csv dead_flag==silent_live (audio 0-vien, in_death==0)",
        "n_clicks": len(clicks),
        "n_fired": n["fired"],
        "n_no_fire": n["no_fire"],
        "n_unknown": n["unknown"],
        "records": recs,
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=2)

    print("# net_eaten — silent_live x ammo-HUD  (frame sach only, else unknown)")
    print(f"{'t_click':>9} {'hold':>6} {'before':>7} {'after':>6}  cls")
    for r in recs:
        b = "-" if r["ammo_before"] is None else r["ammo_before"]
        a = "-" if r["ammo_after"] is None else r["ammo_after"]
        print(f"{r['t_click_video']:>9.3f} {r['hold_ms']:>6.1f} {b:>7} {a:>6}  {r['cls']}")
    print(f"\nTONG {len(clicks)} silent_live: fired {n['fired']} · "
          f"no_fire {n['no_fire']} · unknown {n['unknown']}")
    print("->", args.out)


def demo():
    assert classify(23, 23) == "no_fire"
    assert classify(24, 23) == "fired"
    assert classify(None, 23) == "unknown"
    assert classify(23, None) == "unknown"
    assert classify(22, 24) == "unknown"  # reload
    print("demo OK")


if __name__ == "__main__":
    if "--demo" in sys.argv:
        demo()
    else:
        main()
