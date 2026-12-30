# SPDX-License-Identifier: GPL-3.0-only
"""Conservative OpenCV board proposal. '?' is covered, '.' is candidate empty.

Never infer treasure identity from a missing blue tile. Unrecognised cells are '!'.
Recognition is a proposal requiring verification, not input-authorisation.
"""
from dataclasses import dataclass, asdict, field
from functools import lru_cache
from pathlib import Path
import cv2
import numpy as np


@lru_cache(None)
def fragment_templates():
    import json
    root=Path(__file__).parent
    records=json.loads((root/'fragments.json').read_text(encoding='utf-8'))
    return [(cv2.GaussianBlur(cv2.imdecode(np.fromfile(str(root/'templates'/item['file']),dtype=np.uint8),cv2.IMREAD_COLOR),(5,5),0),item) for item in records]


def normalised_pixels(images):
    pixels=np.asarray(images,dtype=np.float32).reshape(len(images),-1,3)
    pixels=pixels-pixels.mean(axis=1,keepdims=True)
    flat=pixels.reshape(len(images),-1)
    return flat/np.maximum(np.sqrt(np.sum(flat*flat,axis=1,keepdims=True)),1e-12)


@lru_cache(None)
def fragment_bank(blue_only=False):
    templates=fragment_templates()
    if blue_only:
        templates=[(image,rule) for image,rule in templates if rule.get('can_be_blue',False)]
    return normalised_pixels([image for image,rule in templates]),[rule for image,rule in templates]


def match_fragment(image,n,box,row,col,blue_only=False):
    """Match a visible tile even when a diagnostic screenshot crops other columns."""
    left,top,w,h=box;variants=[]
    for zoom in (.93,1,1.07):
        half=.38*zoom
        for dy in (-.06,-.03,0,.03,.06):
            for dx in (-.06,-.03,0,.03,.06):
                raw=image[round(top+(row+.5-half+dy)*h/n):round(top+(row+.5+half+dy)*h/n),round(left+(col+.5-half+dx)*w/n):round(left+(col+.5+half+dx)*w/n),:3]
                if raw.size:variants.append(cv2.GaussianBlur(cv2.resize(raw,(48,48),interpolation=cv2.INTER_AREA),(5,5),0))
    if not variants:return None
    bank,rules=fragment_bank(blue_only)
    # Batched per-channel normalised correlation, equivalent to CCOEFF_NORMED.
    # Avoid thousands of Python/OpenCV calls for several visible fragments.
    scores=np.clip(normalised_pixels(variants)@bank.T,-1,1).max(axis=0)
    matches={}
    for score,rule in zip(scores,rules):
        score=float(score)
        offsets=rule.get('offsets',[[0,0],[rule['dr'],rule['dc']]])
        hypothesis=(rule['w'],rule['h'],tuple(sorted(tuple(o) for o in offsets)))
        if hypothesis not in matches or score>matches[hypothesis][0]:matches[hypothesis]=(score,rule)
    matches=sorted(matches.values(),key=lambda p:p[0],reverse=True)
    if matches and matches[0][0]>.92:
        second=matches[1][0] if len(matches)>1 else 0
        if matches[0][0]-second>.035:return matches[0]
    return None


@dataclass
class Board:
    n: int
    box: tuple
    cells: list
    blue_scores: list
    empty_scores: list
    support: int
    confidence: float
    located_proposals: list = field(default_factory=list)

    def to_dict(self): return asdict(self)

    def center(self,index):
        y,x=divmod(index,self.n);left,top,w,h=self.box
        return left+(x+.5)*w/self.n,top+(y+.5)*h/self.n


def detect(image, n=None, box=None):
    if image is None or image.ndim!=3: raise ValueError('图片无效')
    height,width=image.shape[:2]
    hsv=cv2.cvtColor(image[:,:,:3],cv2.COLOR_BGR2HSV)
    blue=cv2.inRange(hsv,(78,55,105),(133,255,255))
    if box is None:
        # Contours are only used as anchors; missing/dug cells remain part of the grid.
        # Thin antialiased cyan bridges can connect neighbouring tiles in WeChat.
        anchors=cv2.erode(blue,np.ones((3,3),np.uint8))
        contours,_=cv2.findContours(anchors,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        candidates=[];regions=[]
        minimum_y=0 if .85<width/height<1.35 else height*.38
        for c in contours:
            x,y,w,h=cv2.boundingRect(c)
            if y>=minimum_y and min(w,h)>=width*.035 and max(w,h)<width*.7 and cv2.contourArea(c)>w*h*.25:
                regions.append((x,y,w,h))
            if y<minimum_y or min(w,h)<width*.035 or max(w,h)>width*.16: continue
            if .73<w/h<1.32 and cv2.contourArea(c)>w*h*.35:
                candidates.append((x,y,w,h))
        if len(candidates)<5: raise ValueError('格子边界不足，请玩家点击或反馈截图。')
        best=None;seen_geometry=set()
        for seed in candidates:
            pitch=(seed[2]+seed[3])/2+3
            similar=[r for r in candidates if abs((r[2]+r[3])/2-(pitch-3))<pitch*.16]
            if len(similar)<5:continue
            # Adjacent-centre distances give a better pitch than rounded tile corners.
            diffs=[]
            for a in similar:
                for b in similar:
                    if abs(a[1]-b[1])<pitch*.2:
                        d=b[0]-a[0]
                        if .8*pitch<d<1.2*pitch:diffs.append(d)
            if diffs:pitch=float(np.median(diffs))
            signature=(round(pitch,2),tuple(similar))
            if signature in seen_geometry:continue
            seen_geometry.add(signature)
            for size in ([n] if n else [5,6,7]):
                compatible_regions=[(rx,ry,rw,rh) for rx,ry,rw,rh in regions
                                    if min(rw,rh)>=pitch*.75 and max(rw,rh)<=pitch*size*1.1
                                    and abs(rw/pitch-round(rw/pitch))<=.25
                                    and abs(rh/pitch-round(rh/pitch))<=.25]
                visited=set()
                for first in similar:
                    for row in range(size):
                        for col in range(size):
                            left=first[0]-col*pitch;top=first[1]-row*pitch
                            if left<0 or top<minimum_y or left+size*pitch>width+3 or top+size*pitch>height+3:continue
                            if (left,top) in visited:continue
                            visited.add((left,top))
                            matched=set()
                            for x,y,w,h in similar:
                                cx=round((x-left)/pitch);cy=round((y-top)/pitch)
                                if 0<=cx<size and 0<=cy<size and abs(x-left-cx*pitch)<pitch*.13 and abs(y-top-cy*pitch)<pitch*.13:
                                    matched.add((cy,cx))
                            # Prefer the smallest grid that explains all anchor tiles.
                            quality=len(matched)-.01*size*size
                            # Joined vertical/horizontal tiles still constrain the
                            # boundary. Ignoring them can shift a sparse board by a
                            # whole column when only isolated squares are anchors.
                            for rx,ry,rw,rh in compatible_regions:
                                if not (left-pitch<rx+rw/2<left+(size+1)*pitch and top-pitch<ry+rh/2<top+(size+1)*pitch):continue
                                overflow=max(0,left-rx-pitch*.25)+max(0,rx+rw-left-size*pitch-pitch*.25)+max(0,top-ry-pitch*.25)+max(0,ry+rh-top-size*pitch-pitch*.25)
                                quality-=overflow/pitch*3
                            if best is None or quality>best[0]:best=(quality,size,left,top,pitch,len(matched))
        if best is None or best[-1]<5:raise ValueError('棋盘定位不稳定，请玩家点击或反馈截图。')
        _,n,left,top,pitch,support=best
        box=(round(left),round(top),round(pitch*n),round(pitch*n))
    else:
        if n not in (5,6,7):raise ValueError('棋盘边长应为 5、6 或 7 格。')
        support=0
    left,top,w,h=box
    if min(left,top)<0 or min(w,h)<=0 or left+w>width+3 or top+h>height+3:
        raise ValueError('棋盘范围超出图片')
    states=[];blues=[];empties=[];proposals=[]
    for r in range(n):
        for c in range(n):
            # Interior avoids cyan borders leaking into an empty-cell classification.
            x1=round(left+(c+.18)*w/n);x2=round(left+(c+.82)*w/n)
            y1=round(top+(r+.18)*h/n);y2=round(top+(r+.82)*h/n)
            patch=hsv[y1:y2,x1:x2]
            if not patch.size:raise ValueError('格子范围无效')
            b=float(np.mean((patch[:,:,0]>=78)&(patch[:,:,0]<=133)&(patch[:,:,1]>55)&(patch[:,:,2]>105)))
            e=float(np.mean((patch[:,:,0]>=160)&(patch[:,:,0]<=179)&(patch[:,:,1]>35)&(patch[:,:,2]>40)&(patch[:,:,2]<165)))
            blues.append(b);empties.append(e)
            state='?' if b>.55 else '.' if e>.85 else '!'
            # Only observed, labelled fragment examples can promote an ambiguous tile.
            # An unfamiliar treasure remains '!' and cannot silently become empty.
            # A solid cover lacks the dark outlines of our blue fragments.
            # Keep all low-blue candidates, including partially exposed radios.
            if state=='!' or (state=='?' and (b<.8 or np.any(patch[:,:,2]<140))):
                match=match_fragment(image,n,box,r,c,blue_only=state=='?')
                if match:
                    score,rule=match;state='H'
                    offsets=rule.get('offsets',[[0,0],[rule['dr'],rule['dc']]])
                    footprint=[(r+dr,c+dc) for dr,dc in offsets]
                    if all(0<=rr<n and 0<=cc<n for rr,cc in footprint):
                        direction={(0,-1):'left',(0,1):'right',(-1,0):'up',(1,0):'down'}[(rule['dr'],rule['dc'])]
                        proposals.append({'cells':sorted(rr*n+cc for rr,cc in footprint),
                                          'w':rule['w'],'h':rule['h'],'anchor':r*n+c,
                                          'direction':direction,'confidence':score,
                                          'evidence':rule['evidence'],
                                          'observed_orientation':rule['observed_orientation']})
                    else:
                        state='!'
            states.append(state)
    return Board(n,tuple(box),states,blues,empties,support,round(sum(s!='!' for s in states)/(n*n),3),proposals)


def annotate(image,board):
    out=image.copy();left,top,w,h=board.box
    for i,state in enumerate(board.cells):
        r,c=divmod(i,board.n)
        x1=round(left+c*w/board.n);y1=round(top+r*h/board.n)
        x2=round(left+(c+1)*w/board.n);y2=round(top+(r+1)*h/board.n)
        color={'?':(80,230,80),'.':(0,210,255),'!':(50,60,255),'H':(255,160,40)}[state]
        cv2.rectangle(out,(x1,y1),(x2,y2),color,2)
        cv2.putText(out,f'{r+1},{c+1} {state}',(x1+4,y1+19),cv2.FONT_HERSHEY_SIMPLEX,.42,color,1,cv2.LINE_AA)
    return out
