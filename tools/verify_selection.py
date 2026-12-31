# -*- coding: utf-8 -*-
"""Acceptance check for E1b training outputs (selection.json + best.pt hashes).

Usage: python tools/verify_selection.py [--work run_v2] [--cfgs RGB,A,B,C13] [--seeds 42,43,44]
Prints per-tag status and writes <work>/verify_report.json (extra file, does not touch runs).
"""
import argparse, hashlib, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
S2_BASE = ROOT / 'S2_spatial_v2'
S2_EXT = ROOT / 'S2_spatial_v2_ext'
INPUTS = {'RGB': [1, 2, 3], 'A': [0, 1, 2, 3], 'B': [1, 2, 3, 7], 'C13': list(range(13)),
          'D': [1, 2, 3, 7], 'E': [1, 2, 3, 7, 11, 12], 'F': [1, 2, 3, 7, 4, 5, 6, 8]}
THRESHOLDS = [i / 100 for i in range(10, 91, 5)]
CHIPS = {0: 4574, 1: 4532, 2: 5023, 3: 4773, 4: 4541}


def digest(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for d in iter(lambda: f.read(1 << 20), b''):
            h.update(d)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', type=Path, default=None)
    ap.add_argument('--work', default='run_v2')
    ap.add_argument('--cfgs', default='')
    ap.add_argument('--seeds', default='42,43,44')
    ap.add_argument('--no-write', action='store_true')
    a = ap.parse_args()
    if a.src is None:
        a.src = S2_EXT if 'ext' in a.work else S2_BASE
    if not a.cfgs:
        a.cfgs = 'D,E,F' if 'ext' in a.work else 'RGB,A,B,C13'
    S = a.src
    W = S / a.work
    plan = json.loads((S / 'plan.json').read_text(encoding='utf-8'))
    ready = json.loads((S / a.work / 'ready.json').read_text(encoding='utf-8'))
    ext = (S / 'train.py').parent.name.endswith('_ext')
    train_sha = digest(S / 'train.py')
    model_sha = digest(S / 'model.py')
    extra = None
    if ext:
        audit = (W / 'D_grid_audit.csv')
        extra = digest(audit) if audit.exists() else None
    report = {'work': str(W), 'train_sha256': train_sha, 'model_sha256': model_sha,
              'd_audit_sha256': extra, 'tags': {}, 'ok': [], 'failed_checks': [], 'missing': []}
    for seed in map(int, a.seeds.split(',')):
        for cfg in a.cfgs.split(','):
            for fold in range(5):
                tag = f'{cfg}_f{fold}_s{seed}'
                d = W / tag
                sp = d / 'selection.json'
                if not sp.exists():
                    report['missing'].append(tag)
                    continue
                errs = []
                try:
                    s = json.loads(sp.read_text(encoding='utf-8'))
                except Exception as e:
                    report['failed_checks'].append([tag, 'json parse: %s' % e]); continue
                ide = s.get('identity', {})
                if ide.get('tag') != tag: errs.append('tag=%r' % ide.get('tag'))
                if ide.get('bands') != INPUTS[cfg]: errs.append('bands=%r' % ide.get('bands'))
                if ide.get('split') != plan['folds'][str(fold)]: errs.append('split mismatch')
                if ide.get('ready') != ready: errs.append('ready mismatch')
                if ide.get('train_sha256') != train_sha: errs.append('train_sha256 mismatch')
                if ide.get('model_sha256') != model_sha: errs.append('model_sha256 mismatch')
                if ext:
                    if cfg == 'D' and not ide.get('transform'): errs.append('D transform note missing')
                    if cfg != 'D' and ide.get('transform') not in (None,): errs.append('unexpected transform')
                bp = d / 'best.pt'
                if not bp.exists(): errs.append('best.pt missing')
                elif digest(bp) != s.get('weight_sha256'): errs.append('best.pt sha != weight_sha256')
                scan = s.get('validation_scan', {})
                if set(scan) != {f'{t:.2f}' for t in THRESHOLDS}: errs.append('scan keys')
                if '0.50' in scan and abs(scan['0.50']['IoU'] - s.get('best_val_iou', -1)) > 1e-6:
                    errs.append('scan 0.50 IoU != best_val_iou')
                if scan:
                    th = max(THRESHOLDS, key=lambda t: (scan[f'{t:.2f}']['IoU'], -abs(t - .50)))
                    if abs(th - s.get('val_threshold', -1)) > 1e-9: errs.append('val_threshold rule')
                if s.get('train_chips') != CHIPS[fold]: errs.append('train_chips=%r' % s.get('train_chips'))
                report['tags'][tag] = dict(ok=not errs, errors=errs,
                                           best_val_iou=round(s.get('best_val_iou', -1), 3),
                                           best_epoch=s.get('best_epoch'), val_threshold=s.get('val_threshold'),
                                           seconds=round(s.get('seconds', -1), 1))
                if errs:
                    report['failed_checks'].append([tag, errs])
                else:
                    report['ok'].append(tag)
    report['n_ok'] = len(report['ok'])
    report['n_missing'] = len(report['missing'])
    print('OK', report['n_ok'], 'MISSING', report['n_missing'], 'BAD', len(report['failed_checks']))
    for t, e in report['failed_checks']:
        print('BAD', t, e)
    if not a.no_write:
        (W / 'verify_report.json').write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding='utf-8')
    if report['missing'] or report['failed_checks']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
