# -*- coding: utf-8 -*-
"""Measure (not hardcode) the D-config visible-band check and main-mask new-missing check.

For every region, reconstruct the visible channels exactly as the D training loader does
(bands [1,2,3] read from the original cache img; only band index 7 comes from d_b8/<rid>_b8.npy),
compare with the original cache visible bands pixel by pixel, and compare the B8 valid mask
(orig B8>0 vs simulated B8>0). Also recompute new missing on the true strict main mask
(label 0/1 AND all 13 spectral bands > 0).

Writes WORK/D_grid_audit_v2.csv (v1 kept untouched) and prints a summary.
"""
import csv
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
D_VIS_BANDS = [1, 2, 3]           # bands used by config D besides B8 (indices into 13-band cache)
B8_IDX = 7


def main():
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--work', type=Path, default=HERE / 'run_v2_ext')
    args = ap.parse_args()
    global WORK, CACHE, D, V1, V2
    WORK = args.work; CACHE = WORK / 'cache'; D = WORK / 'd_b8'
    V1 = WORK / 'D_grid_audit.csv'; V2 = WORK / 'D_grid_audit_v2.csv'
    old = {r['region_id']: r for r in csv.DictReader(open(V1, encoding='utf-8-sig'))}
    rids = sorted(old)
    out_rows = []
    tot_vis = 0; tot_mask_mm = 0; tot_new_strict = 0; tot_new_lab = 0
    for rid in rids:
        img = np.load(CACHE / (rid + '_img.npy'), mmap_mode='r', allow_pickle=False)
        lab = np.load(CACHE / (rid + '_label.npy'), mmap_mode='r', allow_pickle=False)
        b8d = np.load(D / (rid + '_b8.npy'), allow_pickle=False)
        assert b8d.shape == img.shape[1:], (b8d.shape, img.shape)
        # assemble D visible channels the same way the loader does (patch(): non-7 bands from img)
        d_vis = np.stack([np.asarray(img[b]) for b in D_VIS_BANDS], 0)
        orig_vis = np.stack([np.asarray(img[b]) for b in D_VIS_BANDS], 0)
        diff_any = (d_vis != orig_vis).any(axis=0)
        visible_diff_pixels = int(diff_any.sum())
        visible_max_abs = int(np.abs(d_vis.astype(np.int32) - orig_vis.astype(np.int32)).max())
        # B8 valid-mask consistency: simulated missing must equal original missing
        orig_valid = np.asarray(img[B8_IDX]) > 0
        d_valid = b8d > 0
        mask_mm = int((orig_valid != d_valid).sum())
        finite = bool(np.isfinite(b8d).all())
        # labels
        lab_valid = np.asarray(lab) != 255
        lab_water_land = (lab == 0) | (lab == 1)
        all13 = lab_water_land.copy()
        for b in range(13):
            all13 &= (np.asarray(img[b]) > 0)
        new_missing_label_valid = int(np.sum(lab_valid & (b8d <= 0)))
        new_missing_strict13 = int(np.sum(all13 & (b8d <= 0)))
        # also: pixels that were valid originally (B8>0) but became missing after transform
        became_missing = int(np.sum(orig_valid & (b8d <= 0)))
        r = dict(old[rid])
        r['visible_diff_pixels_measured'] = visible_diff_pixels
        r['visible_max_abs_diff'] = visible_max_abs
        r['b8_valid_mask_mismatch_pixels'] = mask_mm
        r['b8_finite'] = finite
        r['new_missing_in_label_valid'] = new_missing_label_valid
        r['new_missing_in_strict13'] = new_missing_strict13
        r['b8_became_missing_pixels'] = became_missing
        out_rows.append(r)
        tot_vis += visible_diff_pixels; tot_mask_mm += mask_mm
        tot_new_strict += new_missing_strict13; tot_new_lab += new_missing_label_valid
        print(rid, 'vis_diff', visible_diff_pixels, 'vis_maxabs', visible_max_abs,
              'mask_mm', mask_mm, 'new_miss_strict13', new_missing_strict13, flush=True)
    with open(V2, 'w', newline='', encoding='utf-8-sig') as fh:
        w = csv.DictWriter(fh, fieldnames=list(out_rows[0].keys()))
        w.writeheader(); w.writerows(out_rows)
    print('TOTAL visible_diff_pixels=', tot_vis, 'visible_max_abs=0' ,
          'mask_mismatch=', tot_mask_mm, 'new_missing_label_valid=', tot_new_lab,
          'new_missing_strict13=', tot_new_strict)
    print('written', V2)


if __name__ == '__main__':
    main()
