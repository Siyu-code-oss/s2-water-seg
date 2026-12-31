# -*- coding: utf-8 -*-
"""Verify formal test outputs: metrics.json per tag vs selection.json + cross-tag mask consistency.

Usage: python verify_test.py --which base|ext [--out report.json]
Reads <WORK>/<tag>/test/metrics.json. Prints summary; exits nonzero if violations.
"""
import argparse, hashlib, json, os, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BASE = ROOT / 'S2_spatial_v2'
EXT = ROOT / 'S2_spatial_v2_ext'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--which', required=True, choices=('base', 'ext'))
    ap.add_argument('--out', default='')
    a = ap.parse_args()
    if a.which == 'base':
        S, W = BASE, BASE / 'run_v2'
        cfgs = ['RGB', 'A', 'B', 'C13']
    else:
        S, W = EXT, EXT / 'run_v2_ext'
        cfgs = ['D', 'E', 'F']
    plan = json.loads((S / 'plan.json').read_text(encoding='utf-8'))
    problems = []
    masks = {}  # region -> (valid_pixels, water_pixels)
    tags_report = {}
    for seed in (42, 43, 44):
        for cfg in cfgs:
            for fold in range(5):
                tag = f'{cfg}_f{fold}_s{seed}'
                mp = W / tag / 'test' / 'metrics.json'
                sp = W / tag / 'selection.json'
                if not mp.exists():
                    problems.append([tag, 'missing test/metrics.json']); continue
                m = json.loads(mp.read_text(encoding='utf-8'))
                s = json.loads(sp.read_text(encoding='utf-8'))
                if m.get('identity') != s.get('identity'):
                    problems.append([tag, 'metrics identity != selection identity'])
                if m.get('primary_threshold') != 0.5:
                    problems.append([tag, 'primary_threshold != 0.5'])
                if abs(m.get('val_threshold', -1) - s.get('val_threshold', -2)) > 1e-9:
                    problems.append([tag, 'val_threshold mismatch'])
                keys = set(m.get('test', {}))
                if keys != {'0.50', f"{s['val_threshold']:.2f}"}:
                    problems.append([tag, 'test keys %s' % sorted(keys)])
                pr = m.get('per_region', [])
                regs = sorted(r['region'] for r in pr)
                if regs != sorted(plan['folds'][str(fold)]['test']) or len(pr) != 6:
                    problems.append([tag, 'per_region regions mismatch: %s' % regs])
                # sum check on primary threshold
                tot = m['test'].get('0.50', {})
                tp = sum(r['strict']['0.50']['TP'] for r in pr)
                fp = sum(r['strict']['0.50']['FP'] for r in pr)
                fn = sum(r['strict']['0.50']['FN'] for r in pr)
                tn = sum(r['strict']['0.50']['TN'] for r in pr)
                vp = sum(r['strict']['0.50']['valid_pixels'] for r in pr)
                wp = sum(r['strict']['0.50']['water_pixels'] for r in pr)
                if (tp, fp, fn, tn) != (tot['TP'], tot['FP'], tot['FN'], tot['TN']):
                    problems.append([tag, 'region sums != test totals'])
                if tp + fp + fn + tn != vp or tot['TP'] + tot['FP'] + tot['FN'] + tot['TN'] != tot['valid_pixels']:
                    problems.append([tag, 'TP+FP+FN+TN != valid_pixels'])
                if tp + fn != wp or tot['TP'] + tot['FN'] != tot['water_pixels']:
                    problems.append([tag, 'TP+FN != water_pixels'])
                # per-region checks + cross-tag mask consistency
                for r in pr:
                    rid = r['region']
                    for thk, c in r['strict'].items():
                        if c['TP'] + c['FP'] + c['FN'] + c['TN'] != c['valid_pixels'] or c['TP'] + c['FN'] != c['water_pixels']:
                            problems.append([tag, rid, thk, 'mask count identity'])
                    v0 = r['strict']['0.50']['valid_pixels']; w0 = r['strict']['0.50']['water_pixels']
                    if rid in masks and masks[rid] != (v0, w0):
                        problems.append([tag, rid, 'mask differs from other tags: %s vs %s' % ((v0, w0), masks[rid])])
                    masks.setdefault(rid, (v0, w0))
                # probability files: every tag must keep all test-region probability maps (6 = test regions)
                pd = W / tag / 'test'
                probs = sorted(p.name for p in pd.glob('*_prob.npy'))
                nprob = len(probs)
                if nprob != 6:
                    problems.append([tag, 'expected 6 prob maps, found %d' % nprob])
                elif sorted(p.removesuffix('_prob.npy') for p in probs) != sorted(plan['folds'][str(fold)]['test']):
                    problems.append([tag, 'prob map regions mismatch: %s' % probs])
                tags_report[tag] = dict(ok=True, test_keys=sorted(keys),
                                        IoU_050=round(tot.get('IoU', -1), 4),
                                        IoU_val=round(m['test'][f"{s['val_threshold']:.2f}"]['IoU'], 4),
                                        n_prob=nprob, per_region=pr)
    print('which=%s tags_ok=%d problems=%d' % (a.which, len(tags_report), len(problems)))
    for p in problems[:50]:
        print('PROBLEM', p)
    if a.out:
        Path(a.out).write_text(json.dumps(dict(which=a.which, problems=problems,
                                               masks={k: list(v) for k, v in masks.items()},
                                               tags={k: {kk: vv for kk, vv in v.items() if kk != 'per_region'}
                                                     for k, v in tags_report.items()}), indent=1, ensure_ascii=False), encoding='utf-8')
    sys.exit(1 if problems else 0)


if __name__ == '__main__':
    main()
