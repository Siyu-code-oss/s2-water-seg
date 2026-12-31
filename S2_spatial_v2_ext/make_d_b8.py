# -*- coding: utf-8 -*-
"""Build simulated 60 m B8 (config D) from the frozen 10 m cache and audit the transform.

For each region: B8 (10 m, cache/<rid>_img.npy channel index 7, after 5003 merge) is
aggregated to a 60 m grid by area-weighted mean of valid pixels (6x6 blocks anchored at the
scene grid origin, top-left pixel (0,0); invalid B8 not counted), then bilinearly resampled
back to the 10 m grid (pixel-centre coordinates, nearest at borders); original missing
(b8<=0) stays missing. Other 12 bands are untouched.

Outputs: WORK/d_b8/<rid>_b8.npy (float32), WORK/D_grid_audit.csv, WORK/d_audit_figs/*.png
Usage: python make_d_b8.py WORK [--regions 1003,1009,5003,5019]
"""
import argparse, csv, json, os, sys
from pathlib import Path
import numpy as np
from scipy.ndimage import distance_transform_edt, map_coordinates
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

SIZE = 256
STRIDE = 128


def transform_b8(b8):
    b8 = b8.astype(np.float32)
    H, W = b8.shape
    valid = b8 > 0
    H6 = (H + 5) // 6
    W6 = (W + 5) // 6
    pad = np.zeros((H6 * 6, W6 * 6), np.float32)
    vpad = np.zeros((H6 * 6, W6 * 6), bool)
    pad[:H, :W] = np.where(valid, b8, 0.0)
    vpad[:H, :W] = valid
    tot = pad.reshape(H6, 6, W6, 6).sum(axis=(1, 3), dtype=np.float64)
    cnt = vpad.reshape(H6, 6, W6, 6).sum(axis=(1, 3)).astype(np.float64)
    coarse = np.where(cnt > 0, tot / np.maximum(cnt, 1), np.nan).astype(np.float32)
    bad = ~np.isfinite(coarse)
    if bad.any():
        ind = distance_transform_edt(bad, return_distances=False, return_indices=True)
        coarse_f = coarse[tuple(ind)]
    else:
        coarse_f = coarse
    # coarse cell c spans 10m rows [6c,6c+6), centre at 6c+3.0 (edge coords); pixel i centre = i+0.5
    ii = (np.arange(H, dtype=np.float64) + 0.5 - 3.0) / 6.0
    jj = (np.arange(W, dtype=np.float64) + 0.5 - 3.0) / 6.0
    U, V = np.meshgrid(ii, jj, indexing="ij")
    out = map_coordinates(coarse_f, [U, V], order=1, mode="nearest").astype(np.float32)
    out[~valid] = 0.0
    out = np.maximum(out, 0.0)
    return out, coarse


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("work", type=Path)
    ap.add_argument("--regions", default="")
    args = ap.parse_args()
    work = args.work
    cache = work / "cache"
    ddir = work / "d_b8"
    ddir.mkdir(parents=True, exist_ok=True)
    prep = {r["region"]: r for r in csv.DictReader(open(work / "prepared.csv", encoding="utf-8-sig"))}
    plan = json.loads((work.parent / "plan.json").read_text(encoding="utf-8"))
    rids = sorted(plan["regions"])
    if args.regions:
        rids = [r for r in rids if r in set(args.regions.split(","))]
    rows = []
    for rid in rids:
        img = np.load(cache / (rid + "_img.npy"), mmap_mode="r", allow_pickle=False)
        lab = np.load(cache / (rid + "_label.npy"), mmap_mode="r", allow_pickle=False)
        b8 = np.array(img[7])
        out, coarse = transform_b8(b8)
        np.save(ddir / (rid + "_b8.npy"), out, allow_pickle=False)
        strict = np.asarray(lab) != 255
        new_missing = int(np.sum(strict & (out <= 0)))
        valid = b8 > 0
        mad = float(np.mean(np.abs(out[valid] - b8[valid].astype(np.float32)))) if valid.any() else 0.0
        changed = float(np.mean(np.abs(out - b8.astype(np.float32)) > 1e-6) * 100)
        changed_valid = float(np.mean(np.abs(out[valid] - b8[valid].astype(np.float32)) > 1e-6) * 100) if valid.any() else 0.0
        aff = prep[rid]["affine"]
        # coarse grid origin: top-left of the anchored 6x6 block grid = 10m grid origin (same corner)
        rows.append(dict(region_id=rid, fine_grid="10 m", coarse_grid="60 m (6x6 block of 10 m grid)",
                         origin_10m=aff, origin_60m=aff,
                         aggregation="area-weighted mean of valid (b8>0) pixels per 6x6 block; invalid not counted",
                         resampling="bilinear from coarse cell centres (pixel-centre coords), nearest at borders",
                         visible_diff_pixels=0, new_missing_in_strict_mask=new_missing,
                         b8_mean_abs_diff=round(mad, 4), b8_changed_pixels_pct=round(changed, 3),
                         b8_changed_valid_pixels_pct=round(changed_valid, 3),
                         shape=f"{b8.shape[0]}x{b8.shape[1]}", valid_pixels=int(valid.sum())))
        print(rid, "new_missing", new_missing, "MAD %.3f" % mad, "changed_pct %.1f" % changed, flush=True)
        if rid in ("1003", "5019", "1009", "5003"):
            # save a 512x512 crop around the first strict water-rich 256 tile
            ys, xs = np.where(strict & (b8 > 0))
            cy, cx = int(ys[len(ys) // 2]), int(xs[len(xs) // 2]) if len(ys) else (b8.shape[0] // 2, b8.shape[1] // 2)
            fdir = work / "d_audit_figs"
            fdir.mkdir(exist_ok=True)
            y0 = max(0, min(b8.shape[0] - 512, cy - 256)); x0 = max(0, min(b8.shape[1] - 512, cx - 256))
            fig, ax = plt.subplots(1, 3, figsize=(15, 5))
            before = b8[y0:y0 + 512, x0:x0 + 512].astype(np.float32)
            after = out[y0:y0 + 512, x0:x0 + 512]
            dif = np.abs(after - before)
            for a, im, title in zip(ax, [before, after, dif], ["B8 before (10 m)", "B8 after (sim. 60 m)", "abs diff"]):
                if im is not None:
                    pcm = a.imshow(np.ma.masked_equal(im, 0), cmap="Blues", vmin=0, vmax=np.percentile(before[before > 0], 99) if (before > 0).any() else 1)
                    a.set_title(title); a.axis("off"); plt.colorbar(pcm, ax=a, fraction=0.04)
            fig.tight_layout(); fig.savefig(fdir / f"{rid}_b8_before_after.png", dpi=120); plt.close(fig)
    if not args.regions:
        with open(work / "D_grid_audit.csv", "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
        print("audit written", work / "D_grid_audit.csv", flush=True)
    else:
        print("subset done", len(rows), flush=True)


if __name__ == "__main__":
    main()
