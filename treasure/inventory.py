# SPDX-License-Identifier: GPL-3.0-only
"""Read the visible inventory instead of choosing a preset from a stage number.

Use the local silhouette library and reject ambiguous dimensions.
"""
from dataclasses import dataclass,asdict
from pathlib import Path
from functools import lru_cache
from collections import Counter
import cv2
import numpy as np

TEMPLATES=Path(__file__).parent/'templates'


@lru_cache(None)
def inventory_templates():
    catalog=json_load_catalog()
    result=[('inventory-console.png',(1,2),'console'),('inventory-cola.png',(1,3),'cola')]
    result.extend((f'inventory-trumpet-native-{name}.png',(1,3),'trumpet') for name in ('top','bottom'))
    for item in catalog['items']:
        result.append((f'inventory-ref-{item["id"]}.png',(item['w'],item['h']),item['id']))
    return result


def json_load_catalog():
    import json
    return json.loads((Path(__file__).parent/'catalog.json').read_text(encoding='utf-8'))


@lru_cache(None)
def load_gray(name):
    path=TEMPLATES/name
    return cv2.imdecode(np.fromfile(str(path),dtype=np.uint8),cv2.IMREAD_GRAYSCALE)


@dataclass
class Inventory:
    box: tuple
    remaining: list
    objects: list
    unknown: list
    stage: int | None
    stage_score: float

    def to_dict(self):return asdict(self)


def detect_inventory(image, inventory_only=False):
    height,width=image.shape[:2]
    hsv=cv2.cvtColor(image[:,:,:3],cv2.COLOR_BGR2HSV)
    gray=cv2.inRange(hsv,(0,0,45),(179,95,150))
    roi=np.zeros(gray.shape,np.uint8)
    if inventory_only:
        roi[int(height*.04):int(height*.88),int(width*.12):int(width*.88)]=255
    else:
        # Cropped/partly off-screen windows shift the display away from the old
        # central percentage box. Let rectangle geometry select the inventory.
        roi[:int(height*.45),int(width*.12):int(width*.88)]=255
    gray&=roi
    contours,_=cv2.findContours(gray,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    candidates=[]
    for contour in contours:
        x,y,w,h=cv2.boundingRect(contour)
        if .9<w/h<1.5 and w>width*.22 and h>height*.09 and cv2.contourArea(contour)>w*h*.75:
            candidates.append((cv2.contourArea(contour),(x,y,w,h)))
    if not candidates:raise ValueError('未找到顶部宝藏清单，可能有弹窗或尚未进入寻宝')
    _,box=max(candidates);x,y,w,h=box
    patch=hsv[y:y+h,x:x+w]
    silhouettes=cv2.inRange(patch,(140,45,35),(179,150,105))
    num,labels,stats,centers=cv2.connectedComponentsWithStats(silhouettes)
    objects=[];unknown=[];counts=Counter()
    for sx,sy,sw,sh,area in stats[1:]:
        if area<w*h*.004 or sh<h*.12 or sw<w*.035:continue
        if sw>w*.45 or sh>h*.65:
            unknown.append({'box':[int(x+sx),int(y+sy),int(sw),int(sh)],'score':0,'size':None})
            continue
        mask=silhouettes[sy:sy+sh,sx:sx+sw]
        scores=[]
        for name,wh,ident in inventory_templates():
            template=load_gray(name)
            ratio=sw/sh/(template.shape[1]/template.shape[0])
            if not .78<ratio<1.25:continue
            resized=cv2.resize(mask,(template.shape[1],template.shape[0]),interpolation=cv2.INTER_AREA)>100
            expected=template>100
            iou=float(np.sum(resized&expected)/max(1,np.sum(resized|expected)))
            # A one-pixel outline discrepancy at native small sizes must not turn
            # a known silhouette into unknown. Keep aspect and dimension margins.
            kernel=np.ones((3,3),np.uint8)
            near_expected=cv2.dilate(expected.astype(np.uint8),kernel)>0
            near_observed=cv2.dilate(resized.astype(np.uint8),kernel)>0
            precision=float(np.sum(resized&near_expected)/max(1,np.sum(resized)))
            recall=float(np.sum(expected&near_observed)/max(1,np.sum(expected)))
            score=.5*iou+.25*(precision+recall)
            scores.append((score,wh,ident))
        score,wh,ident=max(scores,default=(0,None,None))
        dimensional_scores={dim:max(s for s,d,ident in scores if d==dim) for _,dim,_ in scores}
        alternative=max((s for dim,s in dimensional_scores.items() if dim!=wh),default=0)
        record={'box':[int(x+sx),int(y+sy),int(sw),int(sh)],'score':score,'size':list(wh) if wh else None,'type':ident}
        confident = score>=.86 and score-alternative>=.035
        # A 19px syringe can look like the 29px cola after both outlines
        # are resized. Break only that close tie on an intact inventory.
        if (not confident and ident=='syringe' and score>=.88
                and 1.10 <= w/h <= 1.18 and .21 <= sh/h <= .27
                and all(other=='cola' for s,dim,other in scores
                        if dim!=wh and score-s < .035)):
            confident=True
        if confident:
            counts[wh]+=1;objects.append(record)
        else:unknown.append(record)
    # Match observed title masks at the scale of the display, never infer a stage
    # merely from the dimensions or composition of the board.
    title=hsv[:int(height*.19),int(width*.13):int(width*.50)]
    white=cv2.inRange(title,(0,0,185),(179,75,255))
    matches=[]
    stages=[(3,156),(4,234),(5,156),(6,234),(9,81)]
    for stage,reference_height in stages:
        template=load_gray(f'stage-{stage}.png')
        scale=h/reference_height
        for adjust in (.94,1,1.06):
            t=cv2.resize(template,None,fx=scale*adjust,fy=scale*adjust,interpolation=cv2.INTER_AREA)
            if t.shape[0]>white.shape[0] or t.shape[1]>white.shape[1]:continue
            _,score,_,location=cv2.minMaxLoc(cv2.matchTemplate(white,t,cv2.TM_CCOEFF_NORMED))
            # Shared 第/关 characters must not conceal a different numeral.
            crop=white[location[1]:location[1]+t.shape[0],location[0]:location[0]+t.shape[1]]
            if scale>1.5:
                # Compare enlarged labels at template resolution. Magnifying a
                # small reference glyph exaggerates aliasing at Retina scale.
                t=template
                crop=cv2.resize(crop,(t.shape[1],t.shape[0]),interpolation=cv2.INTER_AREA)
                score=cv2.matchTemplate(crop,t,cv2.TM_CCOEFF_NORMED)[0,0]
            left=round(t.shape[1]*.35);right=round(t.shape[1]*.60)
            observed=crop[:,left:right]
            numeral=t[:,left:right]
            digit_score=float(cv2.matchTemplate(observed,numeral,cv2.TM_CCOEFF_NORMED)[0,0])
            score=float(score) if digit_score>=.65 else 0
            matches.append((score,stage))
    scores={stage:max((score for score,s in matches if s==stage),default=0) for stage,_ in stages}
    ordered=sorted(((v,k) for k,v in scores.items()),reverse=True)
    stage_score,stage=ordered[0]
    if stage_score<.80 or stage_score-ordered[1][0]<.04:stage=None
    if not counts and not unknown:
        vivid=float(np.mean((patch[:,:,1]>120)&(patch[:,:,2]>120)))
        if vivid<.005:raise ValueError('顶部清单没有可确认的宝藏图案，暂停而非假定已通关')
    return Inventory(tuple(box),[{'w':a,'h':b,'count':count} for (a,b),count in sorted(counts.items())],objects,unknown,stage,stage_score)
