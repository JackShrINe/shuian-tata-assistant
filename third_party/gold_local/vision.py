# bojack-MA/tata-assistant 1c441cd; personal noncommercial study only, see LICENSE.
# Modified: vision only, local templates; excluded all ADB, login and input code.
import cv2
import numpy as np
from pathlib import Path
TEMPLATES={}
DATA_ROOT=Path(__file__).parent
def matches(im,name,box,threshold=.8,scales=(1,)):
    if name not in TEMPLATES:
        p=DATA_ROOT/'templates'/f'{name}.png'
        data=np.frombuffer(p.read_bytes(),np.uint8)
        t=cv2.imdecode(data,0)
        if name=='gold_map_joined':
            color=cv2.imdecode(data,1)
            t=None if color is None else cv2.inRange(cv2.cvtColor(color,cv2.COLOR_BGR2HSV),(35,160,70),(90,255,255))
        TEMPLATES[name]=t
    t=TEMPLATES[name]
    if t is None:return []
    x,y,w,h=box
    a=cv2.cvtColor(im[y:y+h,x:x+w],cv2.COLOR_BGR2GRAY)
    if name=='gold_map_joined':
        a=cv2.inRange(cv2.cvtColor(im[y:y+h,x:x+w],cv2.COLOR_BGR2HSV),(35,160,70),(90,255,255))
    found=[]
    for scale in scales:
        b=cv2.resize(t,None,fx=scale,fy=scale)
        bh,bw=b.shape
        if bh>a.shape[0] or bw>a.shape[1]:continue
        scores=cv2.matchTemplate(a,b,cv2.TM_CCOEFF_NORMED)
        for _ in range(40):
            _,score,_,p=cv2.minMaxLoc(scores)
            if score<threshold:break
            cx,cy=x+p[0]+bw/2,y+p[1]+bh/2
            if all(np.hypot(cx-q[0],cy-q[1])>max(18,bw*.7) for q in found):
                found.append((cx,cy,float(score),bw,bh))
            px,py=p
            scores[max(0,py-bh//2):py+bh//2+1,max(0,px-bw//2):px+bw//2+1]=0
    return sorted(found,key=lambda q:(q[1],q[0]))

def has(im,name,box,threshold=.8):
    return bool(matches(im,name,box,threshold))

def enabled_buttons(im,state):
    # Only wide colored action buttons inside a positively identified assist UI.
    # Excludes the green squad badge, team editor, and map attack-initiation controls.
    box=(330,190,180,685) if state=='gold_list' else (90,865,440,80)
    x,y,w,h=box
    hsv=cv2.cvtColor(im[y:y+h,x:x+w],cv2.COLOR_BGR2HSV)
    mask=cv2.inRange(hsv,(20,85,100),(90,255,255))
    mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((5,5),np.uint8))
    contours,_=cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    result=[]
    for c in contours:
        bx,by,bw,bh=cv2.boundingRect(c)
        if bw<95 or not 25<=bh<=75 or cv2.contourArea(c)<bw*bh*.5:continue
        cx,cy=x+bx+bw/2,y+by+bh/2
        if state=='gold_single' and not has(im,'gold_participate',(90,865,440,80),.76):continue
        # A fully visible card/button is required before a tap.
        if state=='gold_list' and (y+by<205 or y+by+bh>875):continue
        check=(max(0,x+bx-5),max(0,y+by-5),min(540-x-bx+5,bw+10),bh+10)
        if state=='gold_list' and has(im,'gold_applied',check,.75):continue
        if state=='gold_single' and has(im,'gold_pending',(90,860,440,85),.75):continue
        result.append((cx,cy,bw,bh))
    return sorted(result,key=lambda p:p[1])

def detect(frame):
    im=cv2.resize(frame,(540,960))
    state='gold_unknown'
    complete=has(im,'gold_complete',(120,55,360,145),.78) or has(im,'gold_complete_v2',(120,55,360,145),.78)
    confirm=matches(im,'gold_confirm',(130,730,300,155),.8)
    gift_close=matches(im,'gold_gift_close',(470,75,70,85),.9)
    notice=has(im,'gold_appointment_title',(120,140,300,90),.88)
    notice_confirm=matches(im,'gold_notice_confirm',(150,745,250,110),.88) if notice else []
    report=has(im,'gold_report_title',(120,35,310,100),.82)
    blank=matches(im,'gold_blank_continue',(120,780,310,165),.86)
    if has(im,'gold_other_device',(50,405,445,100),.9):state='gold_other_device'
    elif gift_close and has(im,'gold_gift_title',(120,75,300,80),.9):state='gold_gift'
    elif notice:state='gold_notice'
    elif report:state='gold_report'
    elif has(im,'gold_login_notice',(130,265,285,80),.9):state='gold_login'
    elif complete:state='gold_complete'
    elif has(im,'gold_single',(0,480,330,65),.78):state='gold_single'
    elif has(im,'gold_list',(65,105,160,75),.8):state='gold_list'
    elif has(im,'wx_title',(175,45,190,65),.82) and np.mean(im[830:875,5:95])>40:state='gold_map'
    elif (has(im,'gold_map',(175,48,180,60),.82) or has(im,'gold_map_wide',(175,48,180,60),.9)) and np.mean(im[830:875,5:95])>40:state='gold_map'
    elif has(im,'gold_entry',(215,900,115,55),.8):state='gold_home'
    popup_action=None
    if state=='gold_report' and blank:popup_action=(400,min(940,blank[0][1]+30))
    elif state=='gold_unknown':
        if blank:
            state='gold_overlay';popup_action=(400,min(940,blank[0][1]+30))
        # A known circular X plus a dark modal backdrop is a close-only fallback.
        # Do not infer that an arbitrary green button means confirmation.
        elif np.mean(im[0:35])<85 and np.mean(im[925:950])<85:
            close=matches(im,'gold_gift_close',(330,50,210,450),.94,(1,.8,.65,1.2))
            if close:state='gold_overlay';popup_action=close[0][:2]
    # Include the full title above the top row of tiles. Keep the target
    # itself below the fixed map header and above the lower navigation.
    attack_box=(0,108,540,680)
    icons=matches(im,'gold_attack',attack_box,.76,(1,1.03,.96,.8,.65,1.2)) if state=='gold_map' else []
    stacks=[]
    if state=='gold_map':
        for icon in matches(im,'wx_attack',attack_box,.81,(1,1.03,.96,.8,1.2)):
            if all(np.hypot(icon[0]-q[0],icon[1]-q[1])>25 for q in icons):icons.append(icon)
        # Require both the battle label and the exposed attack-card border.
        # Ordinary battle markers alone must never become assist targets.
        battles=matches(im,'gold_battle_label',(0,150,540,630),.85,(.65,.8,1,1.2))
        for x,y,score,w,h in matches(im,'gold_attack_exposed',(0,180,540,610),.9,(1,.8,.65,1.2)):
            scale=h/62
            if not any(abs(b[0]-x-40*scale)<35*scale and abs(b[1]-y+90*scale)<35*scale for b in battles):continue
            # Aim at the exposed left strip instead of the covering battle card.
            p=(x,y+20*scale-35,score,52*scale,25*scale)
            stacks.append(p)
            icons=[q for q in icons if np.hypot(p[0]-q[0],p[1]-q[1])>50*scale]
            icons.append(p)
        for p in matches(im,'gold_attack_multi',attack_box,.76,(1,1.03,.96,.8,.65,1.2)):
            if all(np.hypot(p[0]-q[0],p[1]-q[1])>25 for q in icons):icons.append(p)
        # The front card title can be covered by the card above it.
        # Parallel yellow/black left borders remain visible on a stacked tile.
        for x,y,score,w,h in matches(im,'gold_stack_edge',(0,180,540,610),.9,(.65,.8,1,1.2)):
            scale=w/13
            p=(x+36*scale,y-35*scale,score,52*scale,25*scale)
            stacks.append(p)
            icons=[q for q in icons if np.hypot(p[0]-q[0],p[1]-q[1])>28]
            icons.append(p)
    applied_icons=[]
    for p in icons:
        x,y,score,w,h=p
        scale=w/52
        x0=max(0,int(x-w*.85));y0=max(0,int(y+h*.3))
        box=(x0,y0,min(540-x0,int(w*1.7)),min(960-y0,int(62*scale)))
        stacked=any(np.hypot(x-q[0],y-q[1])<28 for q in stacks)
        done=matches(im,'gold_map_applied',box,.76,(scale*.9,scale,scale*1.1))
        done=done or matches(im,'gold_map_joined',box,.78,(scale*.9,scale,scale*1.1))
        if done and not stacked:
            applied_icons.append(p)
    icons=[p for p in icons if p not in applied_icons]
    horn=matches(im,'gold_horn',(205,795,130,110),.75,(.35,.45,.55,.65,.8,1)) if state=='gold_home' else []
    buttons=enabled_buttons(im,state) if state in ('gold_single','gold_list') else []
    pending=has(im,'gold_pending',(90,860,440,85),.75) if state=='gold_single' else False
    return im,dict(state=state,icons=icons,applied_icons=applied_icons,horn=bool(horn),buttons=buttons,pending=pending,
                   confirm=confirm[0][:2] if complete and confirm else None,
                   gift_close=gift_close[0][:2] if state=='gold_gift' else None,
                   notice_confirm=notice_confirm[0][:2] if state=='gold_notice' and notice_confirm else None,
                   popup_action=popup_action)

def list_stamp(im):
    # Omit countdown headers and action labels. Include territory + leader artwork.
    a=cv2.resize(im[210:870,25:330],(48,100))
    return cv2.cvtColor(a,cv2.COLOR_BGR2GRAY)

def same_page(a,b):
    return a is not None and float(np.mean(cv2.absdiff(a,b)))<3.5

def full_map_view(im):
    hsv=cv2.cvtColor(im,cv2.COLOR_BGR2HSV)
    # Full overview exposes sand margins on both sides of the rectangular map.
    sand=cv2.inRange(hsv,(15,45,130),(35,220,255))
    return all(np.mean(sand[320:600,x:x+12]>0)>.75 for x in (5,523))

def icon_stamp(im,icon):
    x,y,_,w,h=icon;scale=w/52
    # Include the portrait, border layers and nearby tile colors; omit countdown.
    x0=max(0,round(x-43*scale));x1=min(540,round(x+43*scale))
    y0=max(0,round(y+5*scale));y1=min(960,round(y+54*scale))
    if x1<=x0 or y1<=y0:return None
    return cv2.resize(im[y0:y1,x0:x1],(48,28))

class CheckedIcons:
    """Debounce completed inspections across pans and subsequent map sweeps."""
    def __init__(self,ttl=180):
        self.ttl=ttl;self.records=[]
    def contains(self,im,icon,now):
        self.records=[r for r in self.records if r[0]>now]
        stamp=icon_stamp(im,icon)
        return stamp is not None and any(float(np.mean(cv2.absdiff(stamp,r[1])))<9 for r in self.records)
    def remember(self,im,icon,now):
        stamp=icon_stamp(im,icon)
        if stamp is not None:self.records.append((now+self.ttl,stamp))
        self.records=self.records[-400:]

