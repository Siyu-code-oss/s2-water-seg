"""Check the paper summaries against the released test counts, without CUDA."""
import csv
import math
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / 'results'
EXPECTED = {
    'configs': 7, 'by_region': 240, 'contrasts': 8, 'abundance': 3,
    'overlap': 1,
}


def read(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def check_folds():
    counts = read(RESULTS / 'region_counts.csv')
    summary = read(RESULTS / '测试指标_逐标签.csv')
    grouped = defaultdict(list)
    for r in counts:
        grouped[(r['config'], r['fold'], r['seed'])].append(r)
    if len(grouped) != 105 or len(summary) != 105 or len(counts) != 630:
        raise ValueError('Expected 105 tests and 630 held-out area results')
    for t in summary:
        group = grouped.pop((t['cfg'], t['fold'], t['seed']))
        if len(group) != 6 or any(float(r['val_threshold']) != float(t['val_threshold'])
                                 for r in group):
            raise ValueError('Fold or threshold mismatch for ' + t['tag'])
        for key in ('TP', 'FP', 'FN', 'TN'):
            if sum(int(r['fixed_' + key]) for r in group) != int(t[key]):
                raise ValueError('Count mismatch for ' + t['tag'] + ' ' + key)


def equal(a, b):
    if a == b:
        return True
    try:
        return math.isclose(float(a), float(b), rel_tol=0, abs_tol=1e-7)
    except (ValueError, TypeError):
        return False


def compare(out):
    for name, size in EXPECTED.items():
        fn = name + '.csv'
        expected, actual = read(RESULTS / fn), read(out / fn)
        if len(expected) != size or len(actual) != size:
            raise ValueError('Unexpected row count in ' + fn)
        for line, (x, y) in enumerate(zip(expected, actual), start=2):
            if x.keys() != y.keys():
                raise ValueError('Column mismatch in ' + fn)
            for key in x:
                if not equal(x[key], y[key]):
                    raise ValueError(f'{fn}, row {line}, {key}: {x[key]} vs {y[key]}')


def check_regions(out):
    """Check the paired area counts used in the abstract and section 2.5."""
    rows = read(out / 'by_region.csv')
    nir = [r for r in rows if (r['target'], r['control']) == ('B', 'RGB')]
    swir = [r for r in rows if (r['target'], r['control']) == ('E', 'B')]
    if not len(nir) == len(swir) == 30:
        raise ValueError('Expected 30 paired areas per contrast')
    n_nir = sum(all(float(r[k]) > 0 for k in ('s42', 's43', 's44')) for r in nir)
    if n_nir != 24:
        raise ValueError(f'Unexpected count for B vs RGB: {n_nir}')
    gains = [r for r in swir if float(r['mean_pp']) > 0]
    errors = [(float(r['delta_fp_per_100']), float(r['delta_fn_per_100']))
              for r in gains]
    counts = (len(gains), sum(fp < 0 and fn < 0 for fp, fn in errors),
              sum(fp < 0 < fn for fp, fn in errors),
              sum(fn < 0 < fp for fp, fn in errors))
    if counts != (21, 6, 9, 6):
        raise ValueError(f'Unexpected counts for E vs B: {counts}')
    print('B vs RGB: 24 areas gained for all seeds. E vs B: 21 areas gained on average.')
    print('Of these 21, both errors fell in 6, only FP fell in 9, only FN fell in 6.')


def main():
    check_folds()
    with tempfile.TemporaryDirectory() as folder:
        script = ROOT / 'tools/paper_statistics.py'
        subprocess.run([sys.executable, '-B', str(script), '--out', folder], check=True)
        compare(Path(folder))
        check_regions(Path(folder))
    print('Passed: 105 tests, 630 area results and five summary tables.')


if __name__ == '__main__':
    main()
