#!/usr/bin/env python3
r"""
head_layer.py — TẦNG HEAD derive từ body box + công thức C1 mắt-Phát (2026-07-05).

Head KHÔNG phải nhãn độc lập — nó DERIVED:
  C1 (GOLD pilot88, Phát khóa 07-04): head_h = 0.13 × body_h · head_w = 0.845 × head_h
     · top-center body, dịch XUỐNG 0.5×head_h, dịch PHẢI 0.10×head_w.
  + LỆCH per-agent (bảng AGENT_ADJ — đo từ sổ hình dạng agent_gallery bằng mắt, mỗi dòng
    có provenance; agent chưa đo = C1 nguyên bản).

Lệnh:
  --verify-gold   : tái lập 101 head box GOLD từ body box → sai số px (PHẢI ~0 trước khi dùng)
  --gen-shard TAG : sinh dòng class-1 Head cho MỌI body box trong shards/<TAG>/labels
                    → ghi ra shards/<TAG>/labels_head2/ (THƯ MỤC SONG SONG — không đụng
                    labels gốc; merge vào train pool là quyết định riêng)
  --agent-map F   : json {stem: agent} để tra LỆCH per-agent khi gen (mặc định C1 thuần)
Chạy: $env:PYTHONUTF8=1; & D:\AIM\.venv\Scripts\python.exe D:\AIM\tools\head_layer.py --verify-gold
"""
import argparse, json
from pathlib import Path

AIM = Path(r'D:\AIM')

C1 = dict(h_ratio=0.13, w_of_h=0.845, down_of_h=0.5, right_of_w=0.10)

# LỆCH per-agent (delta so C1) — CHỈ thêm khi đo thật từ agent_gallery, kèm provenance.
# schema: agent -> dict(h_ratio=..., down_of_h=..., note='đo từ crop nào, ai đo, ngày')
AGENT_ADJ = {
    # Clove: tóc xù cao — C1 cắt chỏm tóc. Đo mắt-Fable 07-05 trên 3 crop
    # (t100_eg1_00047011 h=349 close-up + dm0703_v2_00001071 h=142 + 00000971 h=132,
    # ảnh so C1↔ADJ: outputs/enemy_gate/likely165/CLOVE_head_adj.png):
    # đầu cao hơn (0.13→0.15) + gần như không dịch xuống (0.5→0.15) thì ôm trọn tóc+cằm cả 3 ca.
    # Re-verify 07-07 trên 6 crop (ADJ_SURVEY): vẫn đúng; mắt Phát ratify "clove chuẩn quá đẹp".
    'Clove': dict(h_ratio=0.15, down_of_h=0.15,
                  note='toc xu — do 3 crop 47011/1071/971, mat-fable 07-05; phat ratify 07-07'),
    # Vyse: mào/crest kim loại cao trên chóp — C1 cắt mào 6/6 crop sạch (dm0703_v2
    # 29206/29256/19204/29281/19229/29181, sheet Vyse_head_C1_adj*.png). Mắt Phát ratify 07-07
    # ("vyse cũng ngon"; h163=19229 gold-ref lệch 1px). h134/h140 lệch trái = POSE nghiêng
    # (2/6, sweep right_of_w 0.10→0.43 phá gold-ref → GIỮ ngang mặc định). ADJ_SURVEY_2026-07-07 §2b.
    'Vyse': dict(h_ratio=0.16, down_of_h=0.15,
                 note='mao kim loai cao — khao 6 crop 07-07, phat ratify (h163 gold-ref)'),
    # Brimstone: nón nồi → đầu RỘNG hơn + đặt cao hơn C1. Đúc bằng ĐO-ĐẦU-THẬT (luật fit-từ-mỏ-neo
    # Phát 07-07) trên 8 crop VETMONG + NEO t104@37.55 bh109; verdict Phát trên BRIM_head_ADJ_v3.png:
    # "6 ô vá-hộp box đỏ chuẩn" / 9 ô hộp-bẩn sai = bệnh HỘP không phải công thức → ratify có điều kiện:
    # công thức đúng trên HỘP SẠCH; hộp headcut/leg-inclusive = đọc-chiều tới khi siết-hộp (v35 ưu tiên 1).
    # Chi tiết: ADJ_SURVEY_2026-07-07.md §2c/2d + PHAT_VERDICTS mục BRIM v3.
    'Brimstone': dict(h_ratio=0.150, w_of_h=0.98, down_of_h=0.40, right_of_w=0.12,
                      note='non noi — do-dau-that 8 crop + neo t104 h109, phat ratify-co-dieu-kien 07-07'),
    # Iso: jacket khối vai → đầu hẹp-tương-đối + cần nâng nhẹ + bớt dịch phải. Đúc đo-đầu-thật
    # 8 crop dms1/t105/t100 (ADJ_SURVEY §Iso); mắt Phát 07-07 khuya ratify trên ISO_head_check.png:
    # "ô 1 + 4 head đẹp chuẩn nhất" (2 neo — con FAIL tổng-kiểm duy nhất được đúc lại thành công).
    'Iso': dict(h_ratio=0.135, w_of_h=0.95, down_of_h=0.42, right_of_w=0.05,
                note='jacket khoi vai — do-dau-that 8 crop, phat ratify neo o1/o4 07-07 khuya'),
    # Các agent khác: khảo sát 31 crop to nhất 26 agent (AGENTADJ_sheet1/2.png 07-05) —
    # C1 đáp đúng đầu; mọi ca lệch còn lại = body-box lỏng/dissolve-FX, KHÔNG phải giải phẫu agent.
    # ⚠ 07-07: verdict máy "C1 đạt" cho Gekko/Sage/Killjoy = LẬT (mắt Phát — hóa ra mis-ID cụm,
    # không phải các con đó; xem outputs/head_khuon/HEAD_FEEDBACK_PHAT.md). KAY/O/Deadlock/Veto C1 giữ.
    # ⚠ Tổng-kiểm 07-07 đêm (mắt Phát 27 hàng): PASS 24 con; Iso + Raze FAIL (hàng đợi đo-đầu-thật/
    # crop-gần — C1 tạm giữ, đọc-chiều); ~40 neo mới trong PHAT_VERDICTS + HEAD_FEEDBACK sổ neo.
}


def head_from_body(x1, y1, x2, y2, agent=None):
    p = dict(C1)
    if agent and agent in AGENT_ADJ:
        p.update({k: v for k, v in AGENT_ADJ[agent].items() if k in p})
    bh = y2 - y1
    hh = p['h_ratio'] * bh
    hw = p['w_of_h'] * hh
    cx = (x1 + x2) / 2 + p['right_of_w'] * hw
    top = y1 + p['down_of_h'] * hh
    return (cx - hw / 2, top, cx + hw / 2, top + hh)


def verify_gold():
    g = json.load(open(AIM / 'outputs' / 'phieu_duyet_dau' / 'GOLD_pilot88_phat.json', encoding='utf-8'))
    errs = []
    for t in g['tiles']:
        hx = head_from_body(*t['body_xyxy'])
        gx = t['head_xyxy']
        e = max(abs(a - b) for a, b in zip(hx, gx))
        errs.append((e, t['idx']))
    errs.sort(reverse=True)
    import statistics
    print(f'n={len(errs)}  max_err={errs[0][0]:.3f}px (idx {errs[0][1]})  '
          f'median={statistics.median(e for e,_ in errs):.3f}px')
    print('top-5 lệch:', [(i, round(e, 2)) for e, i in errs[:5]])
    return errs[0][0]


def gen_shard(tag, agent_map_path=None):
    W, H = 1920, 1080
    shard = AIM / 'dataset_agents' / 'shards' / tag
    amap = json.load(open(agent_map_path, encoding='utf-8')) if agent_map_path else {}
    outd = shard / 'labels_head2'
    outd.mkdir(exist_ok=True)
    n_f = n_b = 0
    for lp in sorted((shard / 'labels').glob('*.txt')):
        lines_out = []
        ag = amap.get(lp.stem)
        for ln in lp.read_text().splitlines():
            p = ln.split()
            if len(p) < 5 or p[0] != '0':
                continue
            cx, cy, w, h = float(p[1]) * W, float(p[2]) * H, float(p[3]) * W, float(p[4]) * H
            x1, y1, x2, y2 = cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2
            hx1, hy1, hx2, hy2 = head_from_body(x1, y1, x2, y2, ag)
            lines_out.append(ln)  # body giữ nguyên
            lines_out.append(f'1 {(hx1+hx2)/2/W:.6f} {(hy1+hy2)/2/H:.6f} '
                             f'{(hx2-hx1)/W:.6f} {(hy2-hy1)/H:.6f}')
            n_b += 1
        if lines_out:
            (outd / lp.name).write_text('\n'.join(lines_out) + '\n', encoding='utf-8')
            n_f += 1
    meta = dict(tool='head_layer.py C1-derive', formula=C1, agent_adj_used=bool(amap),
                note='Head = DERIVED từ body (C1 mắt-Phát khóa 07-04) — KHÔNG phải nhãn head độc lập; '
                     'labels gốc KHÔNG bị đụng; merge vào train = quyết định riêng.',
                n_files=n_f, n_head=n_b)
    (outd / '_META.json').write_text(json.dumps(meta, indent=1, ensure_ascii=False), encoding='utf-8')
    print(f'{tag}: {n_f} file / {n_b} head-line -> {outd}')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--verify-gold', action='store_true')
    ap.add_argument('--gen-shard', default=None)
    ap.add_argument('--agent-map', default=None)
    a = ap.parse_args()
    if a.verify_gold:
        verify_gold()
    if a.gen_shard:
        gen_shard(a.gen_shard, a.agent_map)


if __name__ == '__main__':
    main()
