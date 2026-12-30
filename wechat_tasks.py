"""WeChat-only adapters. Coordinates are fractions of the calibrated game area."""
from pathlib import Path
from functools import lru_cache
import time
import cv2
import numpy as np
from third_party.tt_mainline.match import locate

ROOT=Path(__file__).parent/'third_party'/'tt_mainline'

@lru_cache(None)
def template(name,scale):
    raw=cv2.imdecode(np.frombuffer((ROOT/(name+'.png')).read_bytes(),np.uint8),0)
    return cv2.resize(raw,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA)

def boss_control(gray,name,left,right):
    # Compare softened text to tolerate antialiased strokes at WeChat scales.
    height=len(gray)
    top,bottom=round(height*.81),round(height*.97)
    strip=gray[top:bottom,left:right]
    blurred=cv2.GaussianBlur(strip,(7,7),1.2)
    for scale in (1,.95,1.05):
        glyph=template(name,scale)
        soft=cv2.GaussianBlur(glyph,(7,7),1.2)
        pos=locate(blurred,soft,(0,0,right-left,bottom-top),.84)
        if not pos:continue
        x,y=pos
        h,w=glyph.shape
        patch=strip[y-h//2:y-h//2+h,x-w//2:x-w//2+w]
        if patch[glyph>=212].mean()>=180:
            return (x+left)/432,(y+top)/height

def milestone(frame,gray):
    height=len(gray)
    close=locate(gray,template('milestone-close',1),(183,height-60,249,height),.84,lit=True)
    if not close:return None
    star=locate(gray,template('milestone-star',1),(2,12,82,height-56),.83,lit=True)
    if not star:return None
    color=cv2.resize(frame,(432,height))
    hsv=cv2.cvtColor(color,cv2.COLOR_BGR2HSV)
    mask=cv2.inRange(hsv,(17,130,215),(39,255,255))
    boxes=cv2.connectedComponentsWithStats(mask)[2][1:]
    candidates=[]
    for x,y,w,h,area in boxes.tolist():
        if not (105<=w<=171 and 68<=h<=115 and area>=3600):continue
        if not (80<=x and x+w<=425 and y+h<height-50):continue
        bounds=(x,y+h//2,x+w,y+h)
        for scale in (1,.95,1.05,.9,1.1,.85):
            pt=locate(gray,template('wx-unlock',scale),bounds,.77,lit=True)
            if pt:
                candidates.append((pt[0]/432,pt[1]/height))
                break
        else:return '等待解锁按钮',None
    if len(candidates)==1:return '领取通关奖励',candidates[0]
    if candidates:return '等待解锁按钮',None
    return '奖励页返回', (close[0]/432,close[1]/height)

def mainline(frame,retry=False):
    # Keep icon proportions. Search bottom-anchored controls relative to the footer.
    h,w=frame.shape[:2]
    if abs(h/w-622/356)<=.03 and (w,h)!=(356,622):
        frame=cv2.resize(frame,(356,622),interpolation=cv2.INTER_CUBIC)
        h,w=frame.shape[:2]
    height=round(432*h/w)
    gray=cv2.resize(cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY),(432,height))
    reward=milestone(frame,gray)
    if reward:return reward
    def find(name,left,top,right,bottom,threshold=.78):
        bounds=(left,max(0,round(top*height)),right,min(height,round(bottom*height)))
        for scale in (1,.95,1.05,.9,.85,.8):
            pos=locate(gray,template(name,scale),bounds,threshold,lit=name!='defeat')
            if pos:return (pos[0]/432,pos[1]/height)
    if find('defeat',90,.15,350,.45) and find('retry',45,.77,280,.98):
        if retry:return '战败后重试',find('retry',45,.77,280,.98)
        return '战败，已停止',None
    if find('boss-victory',90,.18,340,.49):
        return '胜利继续',find('boss-continue',245,.82,422,.995)
    if label:=find('formation',0,.52,166,.8):
        y=round(label[1]*height)
        counts=gray[y-18:y+18,98:174]
        def score(name):
            return cv2.minMaxLoc(cv2.matchTemplate(counts,template(name,1),cv2.TM_CCOEFF_NORMED))[1]
        if max(score('wx-full'),score('formation-count'))<max(.87,score('partial-count')+.045):
            return '未确认满员，已停止',None
        for name in ('auto','boss'):
            pt=find(name,235,.85,432,1)
            if not pt and name=='boss':pt=boss_control(gray,name,235,432)
            if pt:return '当前阵容出战',pt
    if find('map',295,.64,432,.94) or (
        find('map-chapter-reward',120,.03,310,.14,.84) and
        locate(gray,template('map',1)[52:70,7:65],(325,round(height*.74),430,round(height*.87)),.8,lit=True)
    ):
        if again:=find('map-retry',90,.77,340,.98):
            return ('重新进入上阵页',again) if retry else ('重试页面，已停止',None)
        for name in ('map-boss','map-fight'):
            pt=find(name,90,.77,340,.98)
            if not pt and name=='map-boss':pt=boss_control(gray,name,90,340)
            if pt:return '进入关卡',pt
    if find('battle',90,.76,350,.99) or (find('battle-badge',190,0,340,.12) and find('clock',290,0,430,.12)):
        return '战斗中',None
    return '未识别',None

class Gold:
    def __init__(self):
        from third_party.gold_local import vision
        self.v=vision
        self.checked=vision.CheckedIcons(ttl=90)
        self.opening=vision.CheckedIcons(ttl=3)
        self.awaiting=None
        self.page=None
        self.scrolls=0

    def read(self,frame):
        im,d=self.v.detect(frame)
        state=d['state']
        def point(p):
            return float(p[0])/540,float(p[1])/960
        if state=='gold_map':
            self.page=None
            self.scrolls=0
            now=time.monotonic()
            for icon in d['icons']:
                if self.opening.contains(im,icon,now):continue
                if not self.checked.contains(im,icon,now):
                    self.candidate=im,icon
                    return '查看总攻',point(icon)
            return '地图等待新总攻',None
        if state in ('gold_single','gold_list'):
            if self.awaiting is not None:
                self.checked.remember(*self.awaiting,time.monotonic())
                self.awaiting=None
            if d['buttons'] and not d['pending']:
                return '申请参与',point(d['buttons'][0])
            if state=='gold_single':
                if self.v.has(im,'wx_back',(0,850,85,105),.83):
                    return '返回地图',point((43,905))
            else:
                stamp=self.v.list_stamp(im)
                if self.v.same_page(self.page,stamp) or self.scrolls>=12:
                    return '关闭列表',point((270,930))
                self.next_page=stamp
                return '下翻列表',point((290,780))
        if state=='gold_complete' and d['confirm']:
            return '总攻结算',point(d['confirm'])
        return '未识别',None

    def sent(self,label):
        if label=='查看总攻':
            self.awaiting=self.candidate
            self.opening.remember(*self.candidate,time.monotonic())
        elif label=='下翻列表':
            self.page=self.next_page
            self.scrolls+=1

def run(session,stop,emit,mode,minutes,change=False,rack=None,*,on_stage=None):
    end=time.monotonic()+minutes*60
    auto=None
    if change and mode=='main' and not session.observe:
        from wechat_lineups import Auto
        auto=Auto(session,stop,emit,end,rack)
    try:
        _loop(session,stop,emit,mode,end,auto,on_stage)
    except Exception as error:
        if auto and auto.cleared:
            raise RuntimeError(f'换阵尚未完成，请检查并恢复站位。{error}') from error
        raise
    finally:
        if auto:auto.ocr.close()

def _battle_stage(frame):
    # Read from the very frame that supplied the 15/15 check and action point.
    # A failed read only disables the optional retry.
    from wechat_lineups import Detector,OfflineOcr,badge,canonical
    ocr=OfflineOcr()
    try:
        return badge(frame,Detector(ocr),canonical(frame))[0]
    except (RuntimeError,cv2.error):
        return None
    finally:
        ocr.close()

def formation_stage(image,box):
    """Read a deployment badge when binding. Other pages have no stage preview."""
    frame=cv2.cvtColor(np.asarray(image.crop(box)),cv2.COLOR_RGB2BGR)
    if mainline(frame)[0] in ('当前阵容出战','未确认满员，已停止'):
        return _battle_stage(frame)

def _loop(session,stop,emit,mode,end,auto,on_stage=None):
    gold=Gold() if mode=='gold' else None
    read=gold.read if gold else lambda frame:mainline(frame,retry=bool(auto))
    needs_change=False
    planned=None
    previous=last_sent=last_message=None
    unknown=None
    sent_at=0
    sent_stage=None
    reported_stage=None
    next_read=0
    retried=False
    while not stop.is_set() and time.monotonic()<end:
        started=time.perf_counter()
        raw=session.raw_capture()
        l,t,r,b=session.box()
        frame=cv2.cvtColor(np.asarray(raw.crop((l,t,r,b))),cv2.COLOR_RGB2BGR)
        label,point=read(frame)
        now=time.monotonic()
        if now>=end or stop.is_set():break
        key=(label,tuple(round(v*100) for v in point) if point else None)
        if on_stage is not None and mode=='main':
            if label in ('当前阵容出战','未确认满员，已停止'):
                if now>=next_read:
                    stage=_battle_stage(frame)
                    next_read=now+(3 if stage else 1)
                    if stage and stage!=reported_stage:
                        reported_stage=stage
                        on_stage(stage)
            else:
                next_read=0
        # A title moving by one pixel can straddle a rounded coordinate boundary.
        if label in ('查看总攻','领取通关奖励','当前阵容出战') and previous and previous[0]==label:
            if all(abs(x-y)<=1 for x,y in zip(key[1],previous[1])):key=previous
        message=('仅观察 · ' if session.observe else '')+label
        if last_sent and last_sent[0]=='领取通关奖励' and label=='未识别':
            message='等待奖励动画结束'
        if auto and needs_change and label=='当前阵容出战':message='核对当前站位，准备换阵'
        if gold and point and not session.observe:message='准备'+label

        if message!=last_message:
            emit(message)
            last_message=message
        if not session.observe:
            if label.endswith('已停止'):return
            if label in ('未识别','等待解锁按钮'):
                if unknown is None:unknown=now
                if now-unknown>15:raise RuntimeError('15 秒未识别页面，请检查弹窗和游戏区域')
            else:
                unknown=None
            if label in ('战斗中','地图等待新总攻'):last_sent=None
            if point and key==previous:
                repeated_reward=label=='领取通关奖励' and last_sent and last_sent[0]==label
                repeat_battle=label=='当前阵容出战' and last_sent and last_sent[0]==label
                retry=False
                if repeat_battle and not retried and sent_stage and 3<=now-sent_at<=8:
                    # Both current frames showed a full lineup and the same
                    # button. Never re-use an old coordinate or replay a swap.
                    near=all(abs(x-y)<=1 for x,y in zip(key[1],last_sent[1]))
                    retry=near and _battle_stage(frame)==sent_stage
                if repeat_battle and not retry:
                    if now-sent_at>8:
                        reason='已补点一次' if retried else '未能核实相同关卡和按钮'
                        raise RuntimeError(f'出战后仍在上阵页，{reason}，请检查游戏窗口')
                elif repeated_reward or (key==last_sent and label!='下翻列表' and not retry):
                    if now-sent_at>8:raise RuntimeError('点击后未确认页面变化，避免重复操作')
                else:
                    if auto and label=='当前阵容出战' and not retry:
                        if auto.prepare() is True:
                            # The old battle-button position predates the scroll.
                            previous=last_sent=None
                            continue
                        if needs_change:
                            planned=auto.apply()
                            needs_change=False
                            previous=last_sent=None
                            continue
                        if planned:
                            auto.read()
                            if auto.stage!=planned:raise RuntimeError('换阵后关卡改变')
                    if label=='当前阵容出战':
                        if not retry:
                            read_stage=_battle_stage(frame)
                            if planned and read_stage and read_stage!=planned:
                                raise RuntimeError('换阵后关卡改变')
                    x,y=point
                    if not (0<x<1 and 0<y<1):raise RuntimeError('坐标越界')
                    target=t+round((b-t)*.5) if label=='下翻列表' else None
                    if time.perf_counter()-started>1 or time.monotonic()>=end:
                        previous=None
                        continue
                    if session.gesture(l+round(x*(r-l)),t+round(y*(b-t)),target) is False:
                        previous=None
                        continue
                    if auto and label in ('战败后重试','重新进入上阵页'):
                        needs_change=True
                    if label=='当前阵容出战':
                        planned=None
                        if retry:
                            emit('仍在同一关上阵页，已补点一次出战')
                        else:
                            sent_stage=read_stage
                        retried=bool(retry)
                    if mode=='main':emit(f'已操作「{label}」，等待确认')
                    if gold:
                        gold.sent(label)
                        emit(f'已操作「{label}」，等待确认')
                    last_sent,sent_at=key,time.monotonic()
                    previous=None
                    stop.wait(1.2)
                    continue
        previous=key
        stop.wait(1.5 if label=='地图等待新总攻' else .42)
    emit('任务已停止' if stop.is_set() else '定时结束')
