"""CPU only. Run in the server environment using: python -B check_B_D.py

Read the frozen B and D training modules and their respective caches. Nothing is
written to either training directory. Each ground pixel is counted only once.
"""
import argparse
import csv
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile

import numpy as np

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent


def module(folder, key):
    script = folder / 'train.py'
    if not script.is_file():
        script = folder / 'train_ext.py'
    sys.path.insert(0, str(folder))
    previous = sys.modules.pop('prepare', None)
    try:
        spec = importlib.util.spec_from_file_location(key, script)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        return m, hashlib.sha256(script.read_bytes()).hexdigest()
    finally:
        sys.path.pop(0)
        sys.modules.pop('prepare', None)
        if previous is not None:
            sys.modules['prepare'] = previous


def once(n):
    # Use 256-wide input windows even on the last strip. Ignore duplicate border pixels.
    if n < 256:
        raise ValueError('A scene dimension is less than 256')
    for k in range(0,n,256):
        idx = min(k,n-256)
        yield idx,slice(k-idx,256)


def check(b,d,base,ext,rid):
    a=b.load(base/'cache',rid,'img');x=d.load(ext/'cache',rid,'img')
    lab=b.load(base/'cache',rid,'label');dlab=d.load(ext/'cache',rid,'label')
    b8=np.load(ext/'d_b8'/(rid+'_b8.npy'),mmap_mode='r',allow_pickle=False)
    if not (a.shape==x.shape and lab.shape==dlab.shape==a.shape[1:]==b8.shape):
        raise ValueError('Different grids: '+rid)
    if b.INPUTS['B']!=[1,2,3,7] or d.INPUTS['D']!=[1,2,3,7]:
        raise ValueError('Unexpected channel order')
    totals=np.zeros(7,dtype=np.int64)
    for y,sy in once(lab.shape[0]):
        for xx,sx in once(lab.shape[1]):
            ref=b.patch(a,b.INPUTS['B'],y,xx)[:,sy,sx]
            alt=d.patch(x,d.INPUTS['D'],y,xx,b8)[:,sy,sx]
            tile=np.s_[y+sy.start:y+256,xx+sx.start:xx+256]
            v=lab[tile]!=255
            expected=np.clip(np.asarray(b8[tile],dtype=np.float32)/10000.0,0,1.5)
            totals+=[v.size,np.count_nonzero((ref[:3]!=alt[:3]).any(axis=0)),
                     np.count_nonzero(lab[tile]!=dlab[tile]),np.count_nonzero(alt[3]!=expected),
                     np.count_nonzero((ref[3]>0)!=(alt[3]>0)),np.count_nonzero(v&(ref[3]!=alt[3])),
                     np.count_nonzero(~np.isfinite(alt))]
    n,rgb,mask,wrong,valid,changed,bad=map(int,totals)
    ok=n==lab.size and not (rgb or mask or wrong or valid or bad) and changed>0
    return dict(region=rid,checked_pixels=n,visible_diff_pixels=rgb,strict_label_diff=mask,
                d_b8_vs_transformed_diff=wrong,b8_validity_diff=valid,b8_changed_in_strict=changed,
                d_nonfinite=bad,passed=ok)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--base',type=Path,default=ROOT/'S2_spatial_v2')
    ap.add_argument('--ext',type=Path,default=ROOT/'S2_spatial_v2_ext')
    ap.add_argument('--base-work',type=Path);ap.add_argument('--ext-work',type=Path)
    ap.add_argument('--out',type=Path,default=Path.home())
    args=ap.parse_args()
    base=args.base_work or args.base/'run_v2';ext=args.ext_work or args.ext/'run_v2_ext'
    b,hb=module(args.base,'base_reader');d,hd=module(args.ext,'ext_reader')
    plan=json.loads((args.base/'plan.json').read_text(encoding='utf-8-sig'))
    ids=sorted(plan['regions']);assert len(ids)==30
    if plan!=json.loads((args.ext/'plan.json').read_text(encoding='utf-8-sig')):
        raise ValueError('Baseline and extension plans differ')
    report=[]
    for r in ids:
        row=check(b,d,base,ext,r);report.append(row);print(r,row['passed'],flush=True)
    dest=Path(tempfile.mkdtemp(prefix='B_D_checks_',dir=args.out))/'B_D_input_audit.csv'
    with dest.open('x',encoding='utf-8-sig',newline='')as f:
        writer=csv.DictWriter(f,fieldnames=[*report[0],'base_train_sha256','ext_train_sha256']);writer.writeheader()
        for row in report:writer.writerow(dict(row,base_train_sha256=hb,ext_train_sha256=hd))
    print(dest,flush=True)
    if not all(r['passed']for r in report):raise SystemExit('Please inspect failed rows; no training files were modified.')


if __name__=='__main__':main()
