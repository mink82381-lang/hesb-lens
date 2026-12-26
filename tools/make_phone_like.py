"""Make phone-like versions of labelled development receipts: small, creased, faint, a little turned, JPEG."""
import sys,random,io
import numpy as np
from PIL import Image,ImageFilter
from pathlib import Path
def harden(im,seed):
    r=np.random.default_rng(seed); im=im.convert('RGB')
    w=int(r.uniform(430,620)); im=im.resize((w,int(im.height*w/im.width)),Image.LANCZOS) if im.width>w else im
    a=np.asarray(im).astype(np.float32); h,w=a.shape[:2]
    fade=r.uniform(.45,.75); a=255-(255-a)*fade                          # faint print
    y,x=np.mgrid[0:h,0:w]
    shade=np.ones((h,w),np.float32)
    for _ in range(3):                                                     # folds: a sharp step in brightness
        c=r.uniform(.15,.85)*(h if r.random()<.6 else w); axis=y if c>w or r.random()<.5 else x
        c=r.uniform(.15,.85)*(h if axis is y else w); d=(axis-c)+r.uniform(-.1,.1)*(x if axis is y else y)
        shade*=1-r.uniform(.05,.2)*np.exp(-np.maximum(d,0)/r.uniform(40,160))*(d>0)
        near=np.abs(d)<1.5; a[near]=a[near]*.4+255*.6*shade[near][:,None]   # print is worn away on the fold
    a=np.clip(a*shade[...,None]*np.array([.93,.89,.82],np.float32),0,255)
    im=Image.fromarray(a.astype(np.uint8)).rotate(r.uniform(-1.5,1.5),expand=True,fillcolor=(40,45,60),resample=Image.BICUBIC)
    b=io.BytesIO(); im.save(b,'JPEG',quality=60); b.seek(0); return Image.open(b).convert('RGB')
if __name__=='__main__':
    H=Path('/home/user/hesb-lens'); o=Path('hard'); o.mkdir(exist_ok=True)
    for d in('receipts-50','receipts-30-items'):
        for f in sorted((H/d/'images').iterdir()):
            harden(Image.open(f),int(f.stem)).save(o/f'{f.stem}.jpg',quality=92)
    print(len(list(o.iterdir())))
