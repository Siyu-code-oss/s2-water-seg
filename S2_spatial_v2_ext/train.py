"""Spatially grouped B/C13 pilot and baseline runs. Testing is a separate opt-in command."""
import argparse
import json
from pathlib import Path
import random
import time
import numpy as np
from prepare import HERE, PLAN, WORK, digest, get_plan

INPUTS = {'RGB':[1,2,3], 'A':[0,1,2,3], 'B':[1,2,3,7], 'C13':list(range(13)), 'D':[1,2,3,7], 'E':[1,2,3,7,11,12], 'F':[1,2,3,7,4,5,6,8]}
THRESHOLDS = [i/100 for i in range(10,91,5)]


def positions(n):
    if n < 256: raise ValueError('Scene smaller than a tile')
    return sorted(set(range(0,n-255,128)) | {n-256})


def patch(image, bands, y, x, b8=None):
    ys,xs=int(y),int(x)
    if b8 is None or 7 not in bands:
        a=image[bands,ys:ys+256,xs:xs+256].astype('float32')
    else:
        parts=[]
        for b in bands:
            if b==7:
                parts.append(b8[ys:ys+256,xs:xs+256].astype('float32'))
            else:
                parts.append(image[b,ys:ys+256,xs:xs+256].astype('float32'))
        a=np.stack(parts,0)
    return np.clip(a/10000.0,0,1.5)


def load(cache,rid,key):
    return np.load(cache / (rid+'_'+key+'.npy'), mmap_mode='r', allow_pickle=False)


class TrainTiles:
    def __init__(self,cache,regions,bands,dpath=None):
        self.cache=cache; self.bands=bands; self.arrays={}; self.dpath=dpath
        self.items=[(rid,int(y),int(x)) for rid in regions for y,x in load(cache,rid,'xy')]

    def __len__(self):return len(self.items)

    def __getitem__(self,k):
        rid,y,x=self.items[k]
        if rid not in self.arrays:
            b8=None
            if self.dpath is not None and 7 in self.bands:
                b8=np.load(self.dpath/(rid+'_b8.npy'),mmap_mode='r',allow_pickle=False)
            self.arrays[rid]=(load(self.cache,rid,'img'),load(self.cache,rid,'label'),b8)
        im,label,b8=self.arrays[rid]; a=patch(im,self.bands,y,x,b8); t=label[y:y+256,x:x+256].copy()
        if random.random()<0.5:a=a[:,:,::-1];t=t[:,::-1]
        if random.random()<0.5:a=a[:,::-1,:];t=t[::-1,:]
        r=random.randint(0,3)
        if r:a=np.rot90(a,r,(1,2));t=np.rot90(t,r)
        if random.random()<0.3:a=a*random.uniform(.85,1.15)
        if random.random()<0.3:a=np.power(np.clip(a,1e-4,None),random.uniform(.85,1.15))
        return np.ascontiguousarray(a,dtype='float32'),np.ascontiguousarray(t)


def worker_init(_):
    import torch
    s=torch.initial_seed() % 2**32
    np.random.seed(s);random.seed(s)


def stitch(shape, coords, predict, bs=16):
    acc=np.zeros(shape,dtype='float64');count=np.zeros(shape,dtype='uint16')
    for offset in range(0,len(coords),bs):
        batch=coords[offset:offset+bs]; probs=predict(batch)
        if probs.shape != (len(batch),256,256):raise ValueError('Wrong probability dimensions')
        for (y,x),prob in zip(batch,probs):
            acc[y:y+256,x:x+256]+=prob;count[y:y+256,x:x+256]+=1
    if count.min()==0 or not np.isfinite(acc).all():raise ValueError('Incomplete/non-finite prediction')
    return (acc/count).astype('float32')


def counts(p,lab,th):
    valid=lab!=255;gt=lab==1;pred=p>th
    tp=int(np.count_nonzero(pred & gt));fp=int(np.count_nonzero(pred & valid))-tp
    fn=int(np.count_nonzero(gt))-tp;tn=int(np.count_nonzero(valid))-tp-fp-fn
    return np.array([tp,fp,fn,tn],dtype='int64')


def metrics(cm):
    tp,fp,fn,tn=map(int,cm)
    return dict(TP=tp,FP=fp,FN=fn,TN=tn,valid_pixels=tp+fp+fn+tn,water_pixels=tp+fn,
        IoU=100*tp/max(1,tp+fp+fn),P=100*tp/max(1,tp+fp),R=100*tp/max(1,tp+fn),
        F1=200*tp/max(1,2*tp+fp+fn),OA=100*(tp+tn)/max(1,tp+fp+fn+tn))


def evaluate(model,cache,regions,bands,device,thresholds,broad=False,save_dir=None,dpath=None):
    import torch
    total={t:np.zeros(4,dtype='int64') for t in thresholds};raw=[];model.eval()
    with torch.no_grad():
        for rid in regions:
            img=load(cache,rid,'img');lab=load(cache,rid,'label')
            b8=np.load(dpath/(rid+'_b8.npy'),mmap_mode='r',allow_pickle=False) if (dpath is not None and 7 in bands) else None
            coords=[(y,x)for y in positions(lab.shape[0])for x in positions(lab.shape[1])]
            def run(batch):
                x=np.stack([patch(img,bands,y,x0,b8)for y,x0 in batch])
                return torch.sigmoid(model(torch.from_numpy(x).to(device))).squeeze(1).cpu().numpy()
            prob=stitch(lab.shape,coords,run)
            if save_dir is not None:np.save(save_dir/(rid+'_prob.npy'),prob,allow_pickle=False)
            row=dict(region=rid,n_windows=len(coords),strict={})
            for th in thresholds:
                c=counts(prob,lab,th);total[th]+=c;row['strict'][f'{th:.2f}']=metrics(c)
            if broad:row['any13_diagnostic_at_050']=metrics(counts(prob,load(cache,rid,'broad'),.5))
            raw.append(row)
    return {f'{th:.2f}':metrics(c) for th,c in total.items()},raw


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--cfg',required=True,choices=INPUTS)
    ap.add_argument('--fold',type=int,choices=range(5),default=2)
    ap.add_argument('--seed',type=int,choices=(42,43,44),default=42)
    ap.add_argument('--work',type=Path,default=WORK)
    ap.add_argument('--device',default='cuda');ap.add_argument('--workers',type=int,default=4)
    ap.add_argument('--test',action='store_true',help='Apply already selected weights to the held-out partition')
    ap.add_argument('--save-prob',action='store_true',help='Keep float32 full scene probabilities for --test')
    args=ap.parse_args();plan=get_plan();fold=plan['folds'][str(args.fold)];bands=INPUTS[args.cfg]
    dpath=(args.work/'d_b8') if args.cfg=='D' else None
    if dpath is not None and not dpath.is_dir():raise FileNotFoundError('Missing D transform: '+str(dpath))
    ready=json.loads((args.work/'ready.json').read_text(encoding='utf-8'))
    if (ready['plan_sha256']!=digest(PLAN) or ready['prepare_sha256']!=digest(HERE/'prepare.py') or
        ready['counts_sha256']!=digest(args.work/'prepared.csv')):raise ValueError('Plan or preprocessing changed')
    import torch
    import torch.nn.functional as F
    from torch.utils.data import DataLoader
    from model import UNet
    seed=args.seed;device=torch.device(args.device);cache=args.work/'cache'
    torch.manual_seed(seed);np.random.seed(seed);random.seed(seed)
    torch.backends.cudnn.deterministic=True;torch.backends.cudnn.benchmark=False
    model=UNet(in_ch=len(bands),ds=True,se=False).to(device)
    tag=f'{args.cfg}_f{args.fold}_s{seed}';out=args.work/tag
    xform='B8 60m block-mean6x6(area-weighted valid mean)+bilinear back to 10m grid, original missing kept' if args.cfg=='D' else None
    identity=dict(tag=tag,split=fold,bands=bands,ready=ready,train_sha256=digest(HERE/'train.py'),model_sha256=digest(HERE/'model.py'),transform=xform)
    def reload_model():
        model.load_state_dict(torch.load(out/'best.pt',map_location=device,weights_only=True))
    if args.test:
        chosen=json.loads((out/'selection.json').read_text(encoding='utf-8'))
        if chosen['identity']!=identity or chosen['weight_sha256']!=digest(out/'best.pt'):
            raise ValueError('Training setup or weights changed')
        reload_model();test_dir=out/'test';test_dir.mkdir(exist_ok=False)
        th=chosen['val_threshold']
        results,rows=evaluate(model,cache,fold['test'],bands,device,sorted({.5,th}),True,test_dir if args.save_prob else None,dpath)
        result=dict(identity=identity,primary_threshold=.5,val_threshold=th,test=results,per_region=rows)
        (test_dir/'metrics.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
        print(tag,'test complete');return
    out.mkdir(exist_ok=False)
    dataset=TrainTiles(cache,fold['train'],bands,dpath)
    loader=DataLoader(dataset,batch_size=8,shuffle=True,num_workers=args.workers,drop_last=True,
                      worker_init_fn=worker_init,generator=torch.Generator().manual_seed(seed))
    if len(loader)==0:raise ValueError('No train batches')
    optimizer=torch.optim.Adam(model.parameters(),lr=.001)
    scheduler=torch.optim.lr_scheduler.CosineAnnealingLR(optimizer,60,eta_min=.00001)
    start=time.time();best=-1;best_epoch=0;history=[]
    for epoch in range(1,61):
        model.train();total=0.0
        for x,y in loader:
            x=x.to(device);y=y.to(device);valid=y!=255;z=model(x).squeeze(1)[valid];t=y[valid].float()
            bce=F.binary_cross_entropy_with_logits(z,t);p=torch.sigmoid(z)
            loss=bce+.5*(1-(2*(p*t).sum()+1)/(p.sum()+t.sum()+1))
            optimizer.zero_grad();loss.backward();optimizer.step();total+=loss.item()
        scheduler.step();val,_=evaluate(model,cache,fold['val'],bands,device,[.5],False,None,dpath);iou=val['0.50']['IoU']
        if not np.isfinite(total):raise FloatingPointError('Train loss is not finite')
        history.append(dict(epoch=epoch,loss=total/len(loader),val=val['0.50']))
        print(tag,epoch,'loss',round(total/len(loader),5),'val IoU',round(iou,3),flush=True)
        if iou>best:
            best=iou;best_epoch=epoch;torch.save(model.state_dict(),out/'best.pt')
        elif epoch-best_epoch>=12:break
    reload_model();scan,rows=evaluate(model,cache,fold['val'],bands,device,THRESHOLDS,True,None,dpath)
    threshold=max(THRESHOLDS,key=lambda t:(scan[f'{t:.2f}']['IoU'],-abs(t-.50)))
    info=dict(identity=identity,weight_sha256=digest(out/'best.pt'),best_epoch=best_epoch,best_val_iou=best,
              val_threshold=threshold,validation_scan=scan,per_region_val=rows,history=history,
              seconds=time.time()-start,torch_version=str(torch.__version__),train_chips=len(dataset),
              params=sum(p.numel() for p in model.parameters() if p.requires_grad))
    (out/'selection.json').write_text(json.dumps(info,indent=2),encoding='utf-8')
    print(tag,'validation complete. No held-out test evaluated.')


if __name__=='__main__':main()
