"""Offline PP-OCRv4 inference using OpenCV. All model files ship with the app."""
from pathlib import Path
from threading import local
import sys
import cv2
import numpy as np

ROOT=Path(__file__).resolve().parent/'assets'/'ocr'
_STATE=local()


def _predict(kind,blob):
    net=getattr(_STATE,kind,None)
    if net is None:
        model=ROOT/f'ch_PP-OCRv4_{kind}_infer.onnx'
        try:
            net=cv2.dnn.readNetFromONNX(np.frombuffer(model.read_bytes(),np.uint8))
        except (OSError,cv2.error) as exc:
            raise RuntimeError('内置文字识别模型加载失败，请重新下载完整版本') from exc
        # Windows OpenCV 5.1 can terminate the process when a narrow first
        # input (e.g. the 80px inventory count) is followed by a wider label.
        # Initialize each affected thread once, preserving real input sizes.
        if sys.platform=='win32' and kind=='rec' and blob.shape[-1]<128:
            net.setInput(np.zeros((*blob.shape[:-1],128),dtype=blob.dtype))
            net.forward()
        setattr(_STATE,kind,net)
    net.setInput(blob)
    return net.forward()


def recognize(image):
    if image.size==0 or np.ptp(image)<8:return '',0.
    if image.ndim==2:image=cv2.cvtColor(image,cv2.COLOR_GRAY2BGR)
    h,w=image.shape[:2]
    width=min(960,max(32,round(6*w/h)*8))
    data=cv2.dnn.blobFromImage(image,1/127.5,(width,48),(127.5,)*3)
    probs=_predict('rec',data)[0]
    if not hasattr(_STATE,'keys'):
        _STATE.keys=['']+(ROOT/'keys.txt').read_text(encoding='utf-8').split('\n')+[' ']
    ids=probs.argmax(axis=1)
    idx=np.flatnonzero((ids!=0)&(ids!=np.r_[-1,ids[:-1]]))
    if not len(idx):return '',0.
    score=float(probs[idx,ids[idx]].mean())
    text=''.join(_STATE.keys[i] for i in ids[idx]).strip()
    return text,score


def read_text(image):
    text,score=recognize(image)
    return text if score>=.65 else ''


def lines(image):
    """Detect horizontal UI lines and return coordinates in the original crop."""
    if image.ndim==2:image=cv2.cvtColor(image,cv2.COLOR_GRAY2BGR)
    h,w=image.shape[:2]
    scale=min(3.,1024/max(w,h))
    size=tuple(max(32,round(n*scale/32)*32) for n in (w,h))
    data=cv2.resize(image,size).astype(np.float32)/255
    data=(data-np.float32([.485,.456,.406]))/np.float32([.229,.224,.225])
    pred=_predict('det',np.ascontiguousarray(data.transpose(2,0,1)[None]))[0,0]
    contours,_=cv2.findContours((pred>.3).astype(np.uint8),cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    boxes=[]
    for contour in contours:
        x,y,a,b=cv2.boundingRect(contour)
        if min(a,b)<3 or pred[y:y+b,x:x+a].mean()<.45:continue
        pad=.8*a*b/(a+b)
        l=max(0,int((x-pad)*w/size[0]))
        t=max(0,int((y-pad)*h/size[1]))
        r=min(w,round((x+a+pad)*w/size[0]))
        d=min(h,round((y+b+pad)*h/size[1]))
        if r-l>=3 and d-t>=4:boxes.append((t,l,r,d))
    result=[]
    for t,l,r,d in sorted(boxes):
        text=read_text(image[t:d,l:r])
        if text:result.append(dict(text=text,x=l,y=t,w=r-l,h=d-t))
    return result


class OfflineOcr:
    """Batch API for pre-cropped single-line labels, using one multilingual model."""
    def read(self,crops):
        return [read_text(image) for _,image in crops]

    def close(self):
        # Networks are shared within the task thread and released when it exits.
        pass
