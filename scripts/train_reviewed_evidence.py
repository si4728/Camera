"""Reproducible CPU object-detection candidate training; no deployment/export."""
import argparse
import hashlib
import json
import os
import socket
from pathlib import Path


def verify_dataset(dataset):
    manifest=json.loads((dataset/'manifest.json').read_text(encoding='utf-8'))
    groups={};hashes={};counts={split:0 for split in ('train','val','test')}
    for sample in manifest['samples']:
        split=sample['split'];group=sample['group'];raw=sample['raw_sha256']
        if groups.setdefault(group,split)!=split or hashes.setdefault(raw,split)!=split:raise ValueError('dataset leakage')
        if sample['review']['status']!='approved' or sample['review']['labels_complete'] is not True:raise ValueError('unreviewed sample')
        for role,suffix in (('image','.png'),('label','.txt')):
            path=dataset/('images' if role=='image' else 'labels')/split/(sample['id']+suffix)
            if hashlib.sha256(path.read_bytes()).hexdigest()!=sample[role+'_sha256']:raise ValueError('dataset changed after preparation')
        counts[split]+=1
    if not all(counts.values()):raise ValueError('nonempty independent train/val/test required')
    yaml=json.loads((dataset/'dataset.yaml').read_text(encoding='utf-8'))
    if Path(yaml['path']).resolve()!=dataset.resolve() or any(yaml[s]!=f'images/{s}' for s in counts):raise ValueError('dataset routing changed')
    if list(yaml['names'].values())!=manifest['classes']:raise ValueError('class mapping changed')
    return manifest,counts


def main(argv=None):
    # Candidate jobs operate entirely on local evidence and local pretrained weights.
    os.environ['YOLO_AUTOINSTALL']='false'
    os.environ['OMP_NUM_THREADS']='2';os.environ['MKL_NUM_THREADS']='2';os.environ['OPENBLAS_NUM_THREADS']='2'
    def denied(*args,**kwargs):raise OSError('reviewed training forbids network access')
    socket.socket.connect=denied;socket.socket.connect_ex=denied;socket.create_connection=denied
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dataset',type=Path,required=True);p.add_argument('--model',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True);p.add_argument('--epochs',type=int,default=30)
    p.add_argument('--imgsz',type=int,default=320);p.add_argument('--check-only',action='store_true')
    args=p.parse_args(argv);dataset=args.dataset.resolve();model_path=args.model.resolve()
    args.output=args.output.resolve()
    if not model_path.is_file():raise ValueError('local weights required; downloading models is forbidden')
    if not 1<=args.epochs<=100 or args.imgsz<32 or args.imgsz>640 or args.imgsz%32:raise ValueError('invalid job bounds')
    manifest,counts=verify_dataset(dataset)
    report={'seed':42,'counts':counts,'classes':manifest['classes'],'epochs':args.epochs,'imgsz':args.imgsz,
        'dataset_manifest_sha256':hashlib.sha256((dataset/'manifest.json').read_bytes()).hexdigest(),
        'initial_model_sha256':hashlib.sha256(model_path.read_bytes()).hexdigest(),'automatic_deployment':False}
    args.output.mkdir(parents=True,exist_ok=True)
    if args.check_only:
        (args.output/'preflight.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report));return
    import torch,ultralytics
    from ultralytics import YOLO
    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    report['versions']={'torch':torch.__version__,'ultralytics':ultralytics.__version__}
    model=YOLO(str(model_path))
    model.train(data=str(dataset/'dataset.yaml'),device='cpu',epochs=args.epochs,imgsz=args.imgsz,batch=2,
        workers=0,seed=42,deterministic=True,
        project=str(args.output),name='candidate',exist_ok=False,pretrained=False,amp=False,plots=False)
    candidate=Path(model.trainer.save_dir)/'weights'/'best.pt';best=YOLO(str(candidate))
    report['candidate']=str(candidate)
    report['metrics']={}
    for split in ('val','test'):
        metrics=best.val(data=str(dataset/'dataset.yaml'),split=split,device='cpu',imgsz=args.imgsz,batch=2,workers=0,plots=False)
        report['metrics'][split]={'map50':float(metrics.box.map50),'map50_95':float(metrics.box.map)}
    (args.output/'evaluation.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
