"""WeChat hunt mode. Only use the recognized 200x arena, never fire manually."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import math,re,time
import cv2
import numpy as np
import hunt
from third_party.tt_mainline.toolbox.ocr import WindowsOcr

ASSETS=Path(__file__).parent/'assets/hunt/wx'
POINTS={'lock':(320,522),'rage':(320,455),'exit':(178,599)}
@lru_cache(None)
def template(name):
    return cv2.imdecode(np.frombuffer((ASSETS/(name+'.png')).read_bytes(),np.uint8),1)

def match(im,name,box,threshold,scales=(1,)):
    x,y,r,b=box
    area=im[y:b,x:r]
    for k in scales:
        t=template(name)
        if k!=1:t=cv2.resize(t,None,fx=k,fy=k,interpolation=cv2.INTER_AREA)
        h,w=t.shape[:2]
        if w>r-x or h>b-y:continue
        _,score,_,(i,j)=cv2.minMaxLoc(cv2.matchTemplate(area,t,cv2.TM_CCOEFF_NORMED))
        if score>=threshold and area[j:j+h,i:i+w].mean()>=t.mean()*.76:
            return x+i+w//2,y+j+h//2

def ui_match(im,name,box,threshold):
    direct=match(im,name,box,max(.94,threshold))
    if direct:return direct
    # Suppress differences in antialiasing between WeChat client sizes.
    x,y,r,b=box
    patch=cv2.GaussianBlur(im[y:b,x:r],(7,7),1.1)
    t=cv2.GaussianBlur(template(name),(7,7),1.1)
    h,w=t.shape[:2]
    _,score,_,(i,j)=cv2.minMaxLoc(cv2.matchTemplate(patch,t,cv2.TM_CCOEFF_NORMED))
    if score>=threshold and patch[j:j+h,i:i+w].mean()>=t.mean()*.76:
        return x+i+w//2,y+j+h//2

def lobby_200(ocr,im):
    samples=[('zh-Hans-CN',cv2.resize(im[356:385,x:278],None,fx=3,fy=3))
             for x in (200,210,214,216)]
    values=[m[0] for t in ocr.read(samples) if (m:=re.search(r'[0-9]+',''.join(t.split())))]
    return len(values)>=2 and set(values)=={'200'}

def quantity(ocr,im,y):
    # Repeating the crop gives Windows OCR a text line instead of an isolated glyph.
    from collections import Counter
    roi=im[y-5:y+6,335:345].min(axis=2)
    # Only accept close matches to verified full two-digit crops.
    refs=template('stock_digits')[:,:,0].reshape(-1,11,10)
    for number,ref in zip((18,19,20,20,21,21,22,22),refs):
        if (cv2.matchTemplate(roi,ref,cv2.TM_CCOEFF_NORMED)[0,0]>=.94 and
            all(cv2.matchTemplate(roi[:,x:x+5],ref[:,x:x+5],cv2.TM_CCOEFF_NORMED)[0,0]>=.88
                for x in (0,5))):
            return number
    samples=[]
    for cutoff in (0,85,110,135,160,185):
        ink=255-roi if not cutoff else ((roi<cutoff)*255).astype(np.uint8)
        for scale in (3,4):
            enlarged=cv2.resize(ink,None,fx=scale,fy=scale,interpolation=cv2.INTER_CUBIC)
            tile=np.pad(enlarged,((5,5),(10,10)),constant_values=255)
            line=np.tile(tile,(1,3))
            samples.append(('en-US',line))
            if scale==4:samples.append(('zh-Hans-CN',line))
    votes=Counter()
    for text in ocr.read(samples):
        tokens=text.split()
        if len(tokens)>=2 and len(set(tokens))==1 and re.fullmatch('[0-9]{1,2}',tokens[0]):
            votes[int(tokens[0])]+=1

    if votes:
        value,count=votes.most_common(1)[0]
        if count>=2 and count==sum(votes.values()):return value

def read_coins_mode(ocr,im):
    texts=ocr.read([('zh-Hans-CN',im[4:30,x:244]) for x in (174,178,180)])
    values=[m[0] for t in texts if (m:=re.search(r'[0-9]+',''.join(t.split())))]
    return len(values)>=2 and set(values)=={'200'}

@dataclass
class Scene:
    arena:bool=False
    exit:bool=False
    lock:bool=False
    rage:bool=False
    active:bool=False
    bosses:tuple=()
    marker:tuple|None=None
    score:object=None
    kill:bool=False
    start:tuple|None=None

def frame(session):
    raw=session.raw_capture()
    im=cv2.cvtColor(np.asarray(raw.crop(session.box())),cv2.COLOR_RGB2BGR)
    h,w=im.shape[:2]
    if abs(h/w-622/356)>.03:raise RuntimeError('请校准完整游戏区域，排除微信工具栏')
    return cv2.resize(im,(356,622),interpolation=cv2.INTER_CUBIC)

def marker(im):
    ink=cv2.inRange(im[60:530],(185,221,225),(232,255,255))
    y,x=np.abs(np.mgrid[-21:22,-21:22])
    d=np.hypot(x,y)
    shape=((d>=11)&(d<=15))|((np.minimum(x,y)<=2)&(np.maximum(x,y)>=10)&(np.maximum(x,y)<=19))
    best=.48
    point=None
    for size in (43,39,47):
        t=cv2.resize(shape.astype(np.uint8)*255,(size,size))
        _,val,_,(i,j)=cv2.minMaxLoc(cv2.matchTemplate(ink,t,cv2.TM_CCOEFF_NORMED))
        if val>best:
            # Confirm the red border so a flash or a pointing hand cannot count.
            red=cv2.inRange(im[60+j:60+j+size,i:i+size],(0,20,130),(65,95,211))
            if cv2.countNonZero(red)<65:continue
            best=val
            point=((i+size//2)/356,(60+j+size//2)/622)
    return point

def inspect(im,vision,attacking=False):
    o=Scene()
    o.exit=bool(ui_match(im,'exit',(156,578,200,620),.86))
    o.arena=o.exit and bool(ui_match(im,'badge',(161,0,252,35),.87))
    if not o.arena:
        if ui_match(im,'wx200',(193,340,292,398),.89):
            o.start=ui_match(im,'wxstart',(120,555,290,622),.88)
        elif match(im,'lobby_badge_200',(110,300,306,430),.91,(.33,.32,.34)):
            o.start=match(im,'lobby_start',(50,520,329,622),.9,(.33,.32,.34))
        return o
    if attacking:
        o.kill=bool(match(im,'arena-shaman_score_other',(0,56,356,535),.80,(.33,.30,.36,.27)))
        if o.kill:return o
        o.marker=marker(im)
    o.lock=bool(ui_match(im,'lock',(294,497,346,547),.86))
    o.rage=bool(ui_match(im,'rage',(294,425,346,480),.86))
    o.active=bool(match(im,'arena-lock-active',(290,495,350,558),.78,(.33,.31,.35)))
    scaled=cv2.resize(im,(500,900))
    o.bosses=vision.detect_bosses(scaled)
    ink=cv2.inRange(im[34:50,139:219],(0,135,165),(135,255,255))
    if cv2.countNonZero(ink)>25:o.score=ink>0
    return o

class Round:
    def __init__(self,with_rage,timeout):
        self.with_rage=with_rage
        self.timeout=timeout
        self.candidate=None
        self.started=None
        self.absent=None
        self.last_marker=None
        self.marker_at=None
        self.confirmed=False
        self.used=False
        self.changed=0
        self.previous=None
        self.lost=0

    def step(self,o,now):
        if self.started is None:
            if not o.arena or not o.lock or o.active or (self.with_rage and not o.rage) or not o.bosses or o.score is None:
                self.candidate=None
                return None
            if self.candidate not in o.bosses:
                self.candidate=o.bosses[0]
                return None
            self.initial=o.score
            self.started=now
            return 'lock'
        if not o.arena:return None
        if o.active or o.marker is not None:self.confirmed=True
        if o.kill:return 'death'
        if o.score is not None:
            changed=np.count_nonzero(self.initial!=o.score)>35
            same=self.previous is not None and np.count_nonzero(self.previous!=o.score)<12
            self.changed=(self.changed+1 if same else 1) if changed else 0
            self.previous=o.score
            if self.changed>=2:return 'score'
        if now-self.started>=self.timeout:return 'timeout'
        if self.candidate in o.bosses:self.absent=None
        elif self.absent is None:self.absent=now
        if o.marker is not None:
            if self.last_marker and self.absent is not None and math.dist(self.last_marker,o.marker)>.24:
                self.lost+=1
                if self.lost>=2:return 'transfer'
            else:
                self.lost=0
                self.last_marker=o.marker
                self.marker_at=now
        if self.absent is not None:
            if self.marker_at is not None and now-self.marker_at>.85:return 'lost'
            if self.marker_at is None and now-self.absent>1.8:return 'lost'
        if self.with_rage and not self.used and o.rage and (o.active or o.marker is not None):
            if self.absent is None or (o.marker is not None and self.lost==0):
                self.used=True
                return 'rage'
        return None

def tap(session,point):
    l,t,r,b=session.box()
    session.gesture(l+round(point[0]*(r-l)/356),t+round(point[1]*(b-t)/622))

def run(session,stop,emit,observe,rage,timeout,auto_next,sound,low=None,regions=None):
    observer=observe or session.observe
    vision=hunt.Vision(regions)
    ocr=WindowsOcr()
    def log(message):
        emit('status',message);emit('log',message)
    state=Round(rage,timeout)
    ready=False
    entering=exiting=unknown=None
    first=None
    alarm=hunt.AppearanceAlarm(required_hits=2)
    try:
        log(('仅观察，不点击。' if observer else '自动操作开启。')+'等待确认 200 倍场。')
        while not stop.wait(.045):
            im=frame(session)
            o=inspect(im,vision,state.started is not None)
            now=time.monotonic()
            if exiting is not None:
                if o.start:
                    log('已返回围猎大厅。')
                    if not auto_next:return
                    state=Round(rage,timeout);ready=False;first=None;exiting=None
                elif now-exiting>3:
                    raise RuntimeError('已发送退出，未识别到 200 倍大厅，请核对是否已停止自动开火')
                else:continue
            if not o.arena:
                if state.started is not None:
                    if unknown is None:unknown=now
                    if now-unknown>.65:
                        raise RuntimeError('攻击中失去场地识别，请立即确认游戏已停止射击')
                    continue
                ready=False
                state.candidate=None
                if o.start:
                    unknown=None
                    if observer:
                        if first is None:log('已识别围猎大厅，仅观察模式下请手动进入 200 倍场。')
                        first=o.start
                        continue
                    if entering is not None:
                        if now-entering>5:raise RuntimeError('入场超时，请检查大厅')
                    elif first and math.dist(first,o.start)<=3:
                        if not lobby_200(ocr,im):raise RuntimeError('已识别围猎大厅，未核实 200 倍，请检查倍率')
                        tap(session,o.start);entering=now;log('已点击 200 倍场开始围猎')
                    else:first=o.start
                else:
                    first=None
                    if unknown is None:unknown=now
                    if now-unknown>6:
                        if o.exit:raise RuntimeError('已识别场内退出按钮，请确认场次为 200 倍')
                        raise RuntimeError('未识别到围猎大厅或场内界面，请检查游戏区域与倍率')
                continue
            entering=unknown=None
            if not ready:
                if not read_coins_mode(ocr,im):raise RuntimeError('无法确认 200 倍场，暂停操作')
                if rage and not observer and quantity(ocr,im,465)==0:
                    raise RuntimeError('狂暴库存为 0，请补充或关闭狂暴')
                log('200 倍场 · 等待萨满')
                ready=True
                continue
            if alarm.step(hunt.Observation(scene='arena',bosses=o.bosses),now):
                if sound:emit('sound','萨满出现')
                log('已连续确认萨满头像。'+('仅观察中。' if observer else ''))
            if observer:continue
            action=state.step(o,now)
            if action=='lock':
                tap(session,POINTS['lock']);log('萨满出现，已发送锁定，等待生效')
            elif action=='rage':
                tap(session,POINTS['rage']);log('锁定生效，已发送狂暴')
            elif action:
                reasons={'death':'检测到萨满 30 万飘分','score':'个人积分连续变化，保护性离场',
                         'transfer':'锁定疑似转移','lost':'目标与准星丢失','timeout':'已到攻击时限'}
                tap(session,POINTS['exit']);exiting=now
                if action=='timeout':auto_next=False
                if not state.confirmed and action in ('lost','timeout'):
                    auto_next=False
                    log('未确认锁定生效，停止连刷，请核对道具。')
                log(reasons[action]+'，已点击退出。')
    finally:
        ocr.close()
        if stop.is_set() and state.started is not None and exiting is None:
            log('助手已停止，请手动退出游戏场地以停止自动射击。')

