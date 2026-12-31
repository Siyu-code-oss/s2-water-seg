"""Prepare a separate, read-only-at-training cache. No model or GPU is needed."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
PLAN = HERE / 'plan.json'
WORK = HERE / 'run_v2'
BANDS = ['B1','B2','B3','B4','B5','B6','B7','B8','B8A','B9','B10','B11','B12']


def digest(path, algo='sha256'):
    h = hashlib.new(algo)
    with path.open('rb') as f:
        for data in iter(lambda: f.read(2**20), b''):
            h.update(data)
    return h.hexdigest()


def get_plan():
    plan = json.loads(PLAN.read_text(encoding='utf-8'))
    ids = sorted(plan['regions'])
    if len(ids) != 30 or sorted(sum(plan['blocks'], [])) != ids or len(plan['folds']) != 5:
        raise ValueError('Wrong group membership')
    seen = []
    for fold in plan['folds'].values():
        seen.extend(fold['test'])
        if sorted(sum(fold.values(), [])) != ids or [len(fold[k]) for k in ('train','val','test')] != [19,5,6]:
            raise ValueError('Wrong fold membership')
        for block in plan['blocks']:
            if not any(set(block).issubset(g) for g in fold.values()):
                raise ValueError('Block crosses split: '+str(block))
    if sorted(seen) != ids:
        raise ValueError('Incorrect test coverage')
    return plan


def masks(image, label):
    eligible = (label == 0) | (label == 1)
    strict = eligible & (image > 0).all(axis=0)
    broad = eligible & (image > 0).any(axis=0)
    return strict, broad


def fill(primary, other):
    # Do not look at the label or at model outputs when selecting a spectrum.
    p_ok = (primary > 0).all(axis=0)
    q_ok = (other > 0).all(axis=0)
    take = (~p_ok & q_ok) | (~primary.any(axis=0) & other.any(axis=0))
    primary[:, take] = other[:, take]
    return take, p_ok & q_ok


def chip_coords(valid):
    h, w = valid.shape
    return [(y,x) for y in range(0,h-255,128) for x in range(0,w-255,128)
            if np.count_nonzero(valid[y:y+256,x:x+256]) >= 32768]


def prepare_region(data, cache, rid, spec, hashes):
    import rasterio
    label_file = data / ('usgs_wv2_'+rid+'_CLASS.tif')
    with rasterio.open(label_file) as ref:
        label = ref.read(1)
        crs, affine = ref.crs, ref.transform
    if not crs or min(label.shape) < 256:
        raise ValueError('Check geography or size: '+rid)
    def load(key):
        path = data / (key+'.tif')
        if digest(path,'md5') != hashes[key]:
            raise ValueError('File does not match E0: '+key)
        with rasterio.open(path) as src:
            if (src.crs != crs or src.shape != label.shape or not src.transform.almost_equals(affine,precision=1e-3)
                    or src.count != 16 or list(src.descriptions[:13]) != BANDS):
                raise ValueError('Check alignment and channel names: '+key)
            x = src.read(list(range(1,14)))
            if x.dtype != np.uint16:
                if x.dtype == np.int16 and x.min() >= 0:
                    x = x.astype(np.uint16)
                else:
                    raise ValueError('Expected uint16: '+key)
            return x
    img = load(spec['sources'][0])
    added = common = water_added = 0
    if len(spec['sources']) > 1:
        if rid != '5003' or len(spec['sources']) != 2:
            raise ValueError('Only 5003 may have two sources')
        take, both = fill(img, load(spec['sources'][1]))
        added = int(np.sum(take & (label<=1))); common = int(np.sum(both & (label<=1)))
        water_added = int(np.sum(take & (label==1)))
    strict, broad = masks(img, label)
    water = label == 1
    counts = [int(v.sum()) for v in (strict, strict & water, label<=1, water)]
    if counts != [spec[k] for k in ('n','water','raw_n','raw_water')]:
        raise ValueError('E0b reference mismatch for '+rid+': '+str(counts))
    coords = chip_coords(strict)
    if not coords:
        raise ValueError('No training windows: '+rid)
    covered = np.zeros_like(strict)
    for y,x in coords:
        covered[y:y+256,x:x+256] = True
    if not (covered & water & strict).any():
        raise ValueError('No retained training window covers reference water: '+rid)
    for name, arr in [('img', img), ('label', np.where(strict,label,255).astype('uint8')),
                      ('broad', np.where(broad,label,255).astype('uint8')),('xy', np.asarray(coords,dtype=np.int32))]:
        np.save(cache / (rid+'_'+name+'.npy'),arr,allow_pickle=False)
    return dict(region=rid,raw_labels=counts[2],raw_water=counts[3],strict_labels=counts[0],strict_water=counts[1],
                broad_labels=int(broad.sum()),broad_water=int((broad & water).sum()),train_chips=len(coords),
                train_water_in_union=int((strict & water & covered).sum()),shared_strict=common,
                fill_labels=added,fill_water=water_added,crs=str(crs),affine=tuple(affine)[:6],
                label_sha256=digest(label_file))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data',type=Path,default=Path.home()/'F2/data/usgs/usgs')
    parser.add_argument('--work',type=Path,default=WORK)
    args=parser.parse_args(); plan=get_plan()
    if not args.data.is_dir():raise FileNotFoundError(args.data)
    cache=args.work/'cache';cache.mkdir(parents=True,exist_ok=False)
    rows=[]
    for rid,spec in sorted(plan['regions'].items()):
        row=prepare_region(args.data,cache,rid,spec,plan['md5']); rows.append(row)
        print(rid,'valid',row['strict_labels'],'water',row['strict_water'],'train chips',row['train_chips'],flush=True)
    with (args.work/'prepared.csv').open('x',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=rows[0]);writer.writeheader();writer.writerows(rows)
    info=dict(plan_sha256=digest(PLAN),prepare_sha256=digest(Path(__file__)),regions=len(rows),
              train_chips=sum(q['train_chips'] for q in rows),counts_sha256=digest(args.work/'prepared.csv'))
    (args.work/'ready.json').write_text(json.dumps(info,indent=2),encoding='utf-8')
    print('READY',args.work,info)


if __name__=='__main__':main()
