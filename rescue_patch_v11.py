#!/usr/bin/env python3
r"""
rescue_patch_v11.py — bù RESCUE cho frame gated_review của các shard *_eg1 đã sweep bằng v1.0
(lỗ thiết kế: rescue chỉ chạy frame no-det → frame det-toàn-rác không bao giờ được rescue;
đã vá trong agent_harvest v1.1, script này bù cho shard đã chạy xong, khỏi re-sweep).

Đọc processed_log.jsonl (outcome=gated_review), re-grab frame từ VOD (ffmpeg -ss),
chạy 2 kênh rescue y hệt harvest v1.1, append rescue_candidates.jsonl (đánh dấu patch_v11=true)
+ lưu frame có candidate vào review_nodet. KHÔNG đụng label/ảnh có sẵn.
"""
import argparse, json, subprocess, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from agent_harvest import load_model, onnx_infer_all, probe_video  # noqa: E402
import enemy_gate as eg  # noqa: E402

AIM = Path(r'D:\AIM')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--tag', required=True)
    ap.add_argument('--video', required=True)
    ap.add_argument('--onnx', default=str(AIM / 'best.onnx'))
    ap.add_argument('--conf', type=float, default=0.35)
    ap.add_argument('--rescue-conf', type=float, default=0.10)
    args = ap.parse_args()
    import cv2

    shard = AIM / 'dataset_agents' / 'shards' / args.tag
    review_dir = AIM / 'dataset_agents' / 'review_nodet' / args.tag
    W, H, _, _ = probe_video(args.video)
    sess, inp_name, imgsz, names, _ = load_model(args.onnx, 'dropped spike,enemy,planted spike,teammate')
    name_by_id = {i: n.lower() for i, n in enumerate(names)}
    # metadata-agnostic person-class: keremberke='enemy', v3b/jparedesDS='body'. (swap 07-06)
    person_cls = 'body' if 'body' in name_by_id.values() else 'enemy'

    stems = []
    for ln in (shard / 'processed_log.jsonl').read_text(encoding='utf-8').splitlines():
        try:
            r = json.loads(ln)
            if r.get('outcome') == 'gated_review':
                stems.append((r['stem'], float(r['t'])))
        except (json.JSONDecodeError, KeyError, ValueError):
            continue
    # đã patch rồi thì bỏ (idempotent)
    done = set()
    rc = shard / 'rescue_candidates.jsonl'
    if rc.exists():
        for ln in rc.read_text(encoding='utf-8').splitlines():
            try:
                r = json.loads(ln)
                if r.get('patch_v11'):
                    done.add(r['stem'])
            except json.JSONDecodeError:
                continue
    stems = [(s, t) for s, t in stems if s not in done]
    print(f'{args.tag}: {len(stems)} frame gated_review can patch (da patch truoc: {len(done)})')

    tmp = shard / '_patch_tmp.png'
    n_a = n_b = n_frames_hit = n_skip = 0
    with open(rc, 'a', encoding='utf-8') as logf:
        for stem, t in stems:
            r = subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-ss', f'{t:.3f}',
                                '-i', args.video, '-frames:v', '1', '-y', str(tmp)],
                               capture_output=True)
            fr = cv2.imread(str(tmp)) if r.returncode == 0 else None
            if fr is None:
                n_skip += 1
                continue
            cands = []
            for cid2, cf2, (a1, b1, a2, b2) in onnx_infer_all(sess, inp_name, fr, imgsz,
                                                              args.rescue_conf, 0.5):
                if name_by_id.get(cid2) != person_cls or cf2 >= args.conf:
                    continue
                a1 = max(0.0, min(a1, W)); a2 = max(0.0, min(a2, W))
                b1 = max(0.0, min(b1, H)); b2 = max(0.0, min(b2, H))
                if a2 - a1 < 2 or b2 - b1 < 2:
                    continue
                if (b2 - b1) / H >= 0.55 and b2 / H >= 0.92:
                    continue
                tier, gf = eg.gate_box(fr, (a1, b1, a2, b2))
                if tier == 'likely_enemy':
                    n_a += 1
                    cands.append(dict(channel='lowconf', conf=round(cf2, 3),
                                      xyxy=[round(v, 1) for v in (a1, b1, a2, b2)], feat=gf))
            blobs, note = eg.blob_rescue(fr)
            for bb, ft in blobs:
                n_b += 1
                cands.append(dict(channel='blob', xyxy=[round(v, 1) for v in bb], feat=ft))
            if cands:
                n_frames_hit += 1
                logf.write(json.dumps(dict(stem=stem, t=t, note=note, cands=cands,
                                           patch_v11=True)) + '\n')
                logf.flush()
                dst = review_dir / f'{stem}.png'
                if not dst.exists():
                    review_dir.mkdir(parents=True, exist_ok=True)
                    cv2.imwrite(str(dst), fr)
    tmp.unlink(missing_ok=True)
    print(f'-> patch xong: {n_frames_hit} frame co candidate | A={n_a} B={n_b} | grab_fail={n_skip}')


if __name__ == '__main__':
    main()
