"""Reproduce paired water-segmentation statistics from counts, without model weights."""
import argparse
import csv
import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
CONFIGS = ('RGB', 'A', 'B', 'D', 'E', 'F', 'C13')
PAIRS = [('B','RGB'), ('B','A'), ('D','A'), ('B','D'),
         ('E','B'), ('F','B'), ('C13','B'), ('E','C13')]
SEEDS = (42, 43, 44)
KEYS = ('TP', 'FP', 'FN', 'TN')
MASKS = ('fixed', 'validation', 'relaxed')
PLAN = json.loads((ROOT / 'S2_spatial_v2/plan.json').read_text(encoding='utf-8-sig'))
IDS = sorted(PLAN['regions'])
GROUP = np.array([next(j for j, g in enumerate(PLAN['blocks']) if i in g) for i in IDS])
FOLD = np.array([next(int(j) for j, g in PLAN['folds'].items() if i in g['test']) for i in IDS])


def save(path, rows):
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open('w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys(), lineterminator='\n')
        writer.writeheader()
        for row in rows:
            writer.writerow({k: round(float(v), 9) if isinstance(v,(float,np.floating)) else v
                             for k,v in row.items()})


def export_metrics(root):
    """Extract only numeric counts and split identifiers from the formal test outputs."""
    rows = []
    for cfg in CONFIGS:
        extension = '_ext' if cfg in ('D','E','F') else ''
        folder = root / ('S2_spatial_v2'+extension) / ('run_v2'+extension)
        for fold in range(5):
            for seed in SEEDS:
                tag = f'{cfg}_f{fold}_s{seed}'
                results = json.loads((folder/tag/'test/metrics.json').read_text(encoding='utf-8-sig'))
                if results['identity']['tag'] != tag:
                    raise ValueError(f'Unexpected tag in {tag}')
                threshold = results['val_threshold']
                for q in results['per_region']:
                    row = dict(config=cfg, fold=fold, seed=seed, region=q['region'],
                               val_threshold=threshold)
                    metrics = (q['strict']['0.50'], q['strict'][f'{threshold:.2f}'],
                               q['any13_diagnostic_at_050'])
                    for key,m in zip(MASKS,metrics):
                        for k in KEYS:
                            row[f'{key}_{k}'] = m[k]
                        calculated = 100*m['TP']/(m['TP']+m['FP']+m['FN'])
                        if abs(calculated-m['IoU']) > 1e-6:
                            raise ValueError(f'IoU mismatch for {tag}')
                    rows.append(row)
    return rows


def load_counts(rows):
    arrays = {c:np.zeros((30,3,3,4), dtype=np.int64) for c in CONFIGS}
    seen = set()
    for row in rows:
        i = IDS.index(row['region'])
        j = SEEDS.index(int(row['seed']))
        c = row['config']
        if (c,i,j) in seen or int(row['fold']) != FOLD[i]:
            raise ValueError('Duplicate or incorrect assignment')
        seen.add((c,i,j))
        for l,m in enumerate(MASKS):
            z = np.array([int(row[f'{m}_{k}']) for k in KEYS])
            if np.any(z < 0) or z[0]+z[2] == 0:
                raise ValueError('Invalid counts or empty water reference')
            arrays[c][i,j,l] = z
    if len(seen) != 630:
        raise ValueError('Expected 630 unique config, region and seed combinations')
    reference = arrays['RGB'][:,0:1]
    for a in arrays.values():
        for pairs in ([0,2],[1,3]):
            totals = a[...,pairs].sum(-1)
            if not np.all(totals == reference[...,pairs].sum(-1)) or not np.array_equal(totals[:,:,0],totals[:,:,1]):
                raise ValueError('Reference footprint differs between predictions')
    return arrays


def iou(a):
    return 100*a[...,0]/a[...,:3].sum(-1)


def analyze(arrays, out):
    main = {c:a[:,:,0,:] for c,a in arrays.items()}
    scores = {c:iou(a) for c,a in main.items()}
    ref = main['RGB'][:,0]
    water = ref[:,0]+ref[:,2]
    abundance = 100*water/ref.sum(-1)
    split = np.median(abundance)
    low = abundance < split
    if low.sum()!=15 or len(set(GROUP))!=23:
        raise ValueError('Unexpected split')
    groups = range(23)
    cfg_rows = []
    for c,z in main.items():
        m = scores[c]
        fold_mean = np.mean([iou(z[FOLD==i].sum(0)) for i in range(5)])
        err = 100*z[...,1:3]/water[:,None,None]
        cfg_rows.append(dict(config=c, region_iou=m.mean(),
            spatial_group_iou=np.mean([m[GROUP==g].mean() for g in groups]),
            fold_iou=fold_mean, pooled_iou=iou(z.sum(0)).mean(),
            fp_per_100=err[...,0].mean(), fn_per_100=err[...,1].mean(),
            abs_bias_per_100=np.abs(err[...,0]-err[...,1]).mean()))
    save(out/'configs.csv',cfg_rows)
    # The draw unit is a whole spatial group. Each occurrence keeps all its regions and seeds.
    rng = np.random.default_rng(20261216)
    wt = rng.multinomial(23,[1/23]*23,20000)[:,GROUP]
    wt = wt/wt.sum(1,keepdims=True)
    pairs, per_region = [], []
    for c,k in PAIRS:
        diff = scores[c] - scores[k]
        d = diff.mean(1)
        plus,minus = (diff>0).all(1),(diff<0).all(1)
        lo,hi = np.percentile(wt@d,[2.5,97.5])
        omit = [d[GROUP!=g].mean() for g in groups]
        alt = iou(arrays[c])-iou(arrays[k])
        pairs.append(dict(target=c, control=k,mean_pp=d.mean(),median_pp=np.median(d),
            mean_abs_pp=np.abs(d).mean(),positive_mean=(d>0).sum(),positive_all=plus.sum(),
            mixed=(~(plus|minus)).sum(),negative_all=minus.sum(),over_one_all=(diff>1).all(1).sum(),
            p025=lo,p975=hi,min_drop_group=min(omit),max_drop_group=max(omit),
            drop_lt1000=d[water>=1000].mean(),validation_pp=alt[:,:,1].mean(),relaxed_pp=alt[:,:,2].mean(),
            **{f's{s}':diff[:,j].mean() for j,s in enumerate(SEEDS)}))
        for i,r in enumerate(IDS):
            delta = (main[c][i,:,1:3]-main[k][i,:,1:3]).mean(0)*100/water[i]
            per_region.append(dict(target=c,control=k,region=r,group=GROUP[i],fold=FOLD[i],
                water_px=water[i],valid_px=ref[i].sum(),abundance_pct=abundance[i],
                target_mean=scores[c][i].mean(),control_mean=scores[k][i].mean(),
                mean_pp=d[i],abs_mean_pp=abs(d[i]),delta_fp_per_100=delta[0],delta_fn_per_100=delta[1],
                **{f's{s}':diff[i,j] for j,s in enumerate(SEEDS)}))
    save(out/'contrasts.csv',pairs)
    save(out/'by_region.csv',per_region)
    e = scores['E']-scores['B']
    c = scores['C13']-scores['B']
    absolute = np.abs((scores['E']-scores['C13']).mean(1))
    strata = []
    for name,sel in [('low',low),('high',~low),('low_ge1000',low&(water>=1000))]:
        strata.append(dict(stratum=name,n=sel.sum(),median_split_pct=split,
            E_C13_mean_abs_pp=absolute[sel].mean(),E_C13_median_abs_pp=np.median(absolute[sel]),
            E_C13_over5=(absolute[sel]>5).sum(),E_B_median_pp=np.median(e[sel].mean(1)),
            E_B_median_sd=np.median(e[sel].std(1,ddof=1))))
    save(out/'abundance.csv',strata)
    pe,pc = (e>0).all(1),(c>0).all(1)
    save(out/'overlap.csv',[dict(both=(pe&pc).sum(),E_only=(pe&~pc).sum(),
                                  C13_only=(~pe&pc).sum(),neither=(~pe&~pc).sum())])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--metrics-root',type=Path, help='Directory containing both S2_spatial_v2 folders')
    ap.add_argument('--counts',type=Path,default=ROOT/'results/region_counts.csv')
    ap.add_argument('--out',type=Path,default=ROOT/'analysis_output')
    args = ap.parse_args()
    if args.metrics_root:
        rows = export_metrics(args.metrics_root)
    else:
        with args.counts.open(encoding='utf-8-sig',newline='') as f:
            rows = list(csv.DictReader(f))
    arrays = load_counts(rows)
    if args.metrics_root:
        save(args.out/'region_counts.csv',rows)
    analyze(arrays,args.out)
    print('Verified 630 rows. Output:',args.out)


if __name__ == '__main__':
    main()
