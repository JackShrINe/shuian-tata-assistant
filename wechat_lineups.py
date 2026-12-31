"""Offline stage guides and guarded WeChat formation changes."""
from pathlib import Path
import re,time,json
import cv2
import numpy as np
from third_party.tt_mainline.toolbox.mainline_guides import (
    tatafish_chapter,clashofcritters_guides,source_name as original_source_name,
    family_by_sprite,Guide,family_board)
from functools import lru_cache
from third_party.tt_mainline.toolbox.mainline_vision import Detector
from third_party.tt_mainline.toolbox.mainline_formation import Portraits,card_selected
from local_ocr import OfflineOcr
from third_party.tt_mainline.match import locate
from third_party.tt_mainline.toolbox.mainline_catalog import backup_name

ROOT=Path(__file__).parent/'third_party'/'tt_mainline'

CF_URL='https://critterformations.com/chapter/'
CF_FILE=Path(__file__).parent/'assets/mainline/critter_formations.json'

def source_name(url):
    if url.startswith(CF_URL):return 'Critter Formations'
    return original_source_name(url)

@lru_cache(None)
def supplemental():
    try:records=json.loads(CF_FILE.read_text('utf8'))
    except (OSError,ValueError):return {}
    index={}
    for ch,rows in records.items():
        for row in rows:
            url=row['source_url']
            if not url.startswith(f'{CF_URL}{ch}/#stage-{ch}-'):continue
            board=family_board(row['board'])
            if not board or sum(bool(u) for u in board)!=15:continue
            guide=Guide(int(ch),tuple(row['stages']),url.split('#')[1],
                        row['posted_at'],board,source_url=url,cached=True)
            for level in guide.stages:
                index.setdefault((guide.chapter,level),[]).append(guide)
    return index

def guides(stage):
    chapter,level=stage
    fish=[g for g in tatafish_chapter(chapter) if level in g.stages]
    ordered=fish+list(supplemental().get(stage,()))+list(clashofcritters_guides(*stage))
    result={}
    # Stable sort retains source priority within each team size.
    for guide in sorted(ordered,key=lambda g:-len(g.units)):
        result.setdefault(guide.key,guide)
    return list(result.values())

def native(session):
    im=session.raw_capture()
    return cv2.cvtColor(np.asarray(im.crop(session.box())),cv2.COLOR_RGB2BGR)

@lru_cache(None)
def _icon(name):
    return cv2.imdecode(np.frombuffer((ROOT/(name+'.png')).read_bytes(),np.uint8),0)

def _formation_bounds(frame):
    # A complete 625x1113 game is slightly taller than the original 356x622.
    # Distinguish extra game height from an untrimmed title bar using two
    # independent controls, in the same coordinate system as badge().
    gray=cv2.resize(cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY),(432,755),interpolation=cv2.INTER_CUBIC)
    label=locate(gray,_icon('formation'),(15,424,136,471),.78,lit=True)
    tab=locate(gray,_icon('all'),(0,622,86,690),.80,lit=True)
    return (label and tab and abs(label[1]-449)<=10 and abs(tab[1]-657)<=10
            and abs(label[0]-76)<=6 and abs(tab[0]-37)<=6)

def canonical(frame):
    h,w=frame.shape[:2]
    if not w or not h or not .48<w/h<.66:
        raise RuntimeError(f'游戏区 {w}×{h} 比例异常，请重新绑定并确认已排除微信工具栏')
    if abs(h/w-622/356)>.03 and not _formation_bounds(frame):
        raise RuntimeError(f'游戏区 {w}×{h} 比例异常或未确认上阵页，请选「全部」并检查微信工具栏')
    if (w,h)==(356,622):return frame
    return cv2.resize(frame,(356,622),interpolation=cv2.INTER_CUBIC)

def to_client(box,point):
    left,top,right,bottom=box
    x,y=point
    if not (0<=x<356 and 0<=y<622):raise ValueError('换阵坐标越界')
    return (min(right-1,left+round(x*(right-left)/356)),
            min(bottom-1,top+round(y*(bottom-top)/622)))

def sharpen(gray,strength):
    return cv2.addWeighted(gray,1+strength,cv2.GaussianBlur(gray,(3,3),.85),-strength,0)

def badge(frame,detector,normalized=None):
    # Read the small digits directly from the native crop. Resizing via the
    # 356px board first can distort individual strokes in a 12px glyph.
    def gray_at(source,height):
        return cv2.resize(cv2.cvtColor(source,cv2.COLOR_BGR2GRAY),(432,height),interpolation=cv2.INTER_CUBIC)
    gray=gray_at(frame,755)
    board_gray=gray if normalized is None or normalized is frame else gray_at(normalized,755)
    def samples():
        yield gray
        if board_gray is not gray:yield board_gray
        # Compensate for fractional pixel alignment on the badge only.
        for dx,dy in ((-.25,0),(0,-.25),(.25,0),(0,.25),(-.5,0),(.5,0)):
            transform=np.float32([[1,0,dx],[0,1,dy]])
            yield cv2.warpAffine(gray[:44],transform,(432,44),flags=cv2.INTER_CUBIC)
        for strength in (.65,2):yield sharpen(board_gray,strength)
        yield sharpen(gray_at(normalized if normalized is not None else frame,759),1)
    votes=set()
    for sample in samples():
        reading=detector.read_stage(sample)
        votes.update(v for v in (reading.template,reading.ocr) if v)
        if len(votes)>1:raise RuntimeError('关卡读数不一致，请确认上阵页已停稳')
        if reading.template and reading.template==reading.ocr:
            return reading.template,board_gray
    raise RuntimeError('未读清关卡号，请确认顶部数字完整可见')

def lookup(session):
    o=OfflineOcr()
    try:
        raw=native(session)
        return badge(raw,Detector(o),canonical(raw))[0]
    finally:o.close()

def choose(stage,seen,found):
    for i,g in enumerate(guides(stage),1):
        if len(g.units)==15 and g.key not in seen and all(u.family in found for u in g.units):
            return i,g
    return None

def diff(a,b):
    return float(cv2.absdiff(a,b).mean())

class RackCache:
    """In-memory hints only. A gesture must always use a newly identified card."""
    def __init__(self):
        self.pages=[]
        self.locations={}
        self.binding=None

    def add(self,im,cards):
        page=len(self.pages)
        gray=cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)
        stamps={}
        for family,(x,y) in cards.items():
            # Use the upper artwork, outside the green deployed tick.
            stamp=gray[y-25:y-6,x-19:x+19].copy()
            if stamp.shape!=(19,38):continue
            stamps[family]=(stamp,y)
            self.locations.setdefault(family,[]).append(page)
        self.pages.append(stamps)

    def remember(self,im,cards):
        page=self.position(im)
        if page is None:return
        for family,(x,y) in cards.items():
            if page in self.locations.get(family,()):continue
            stamp=cv2.cvtColor(im[y-25:y-6,x-19:x+19],cv2.COLOR_BGR2GRAY)
            if stamp.shape==(19,38):
                self.pages[page][family]=(stamp,y)
                self.locations[family]=[page]

    def position(self,im):
        # A scroll can end between cached pages. Search across both rows.
        gray=cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)
        hits=[]
        for page in self.pages:
            scores=[]
            for stamp,y in page.values():
                if stamp.std()<=12:continue
                strip=gray[y-28:y-3,5:351]
                score=cv2.minMaxLoc(cv2.matchTemplate(strip,stamp,cv2.TM_CCOEFF_NORMED))[1]
                if score>.80:scores.append(score)
            # Adjacent pages overlap. Prefer the strongest four matches so that
            # a page with more recognized cards does not always win.
            hits.append(sum(sorted(scores,reverse=True)[:4]) if len(scores)>=2 else 0)
        if not any(hits):return None
        return hits.index(max(hits))

    def direction(self,im,wanted):
        if not wanted or not all(f in self.locations for f in wanted):return None
        current=self.position(im)
        if current is None:return None
        targets=[min(self.locations[f],key=lambda p:abs(p-current)) for f in wanted]
        lo,hi=min(targets),max(targets)
        return current-lo<=hi-current

def scan_rack(auto):
    # Build separately: cancelled, incomplete scans never publish partial hints.
    cache=RackCache()
    started=time.monotonic()
    auto.emit('正在扫描角色栏，请勿滑动')
    auto.stage=None
    auto.read()
    auto.portraits.load(auto.sprites,cached_only=True)
    for _ in range(24):
        if slide356(auto,True):break
    else:raise RuntimeError('未找到角色栏起点，请确认已选择「全部」')
    wanted=set(auto.sprites.values())
    for page in range(25):
        im,_=auto.read()
        cards=cards356(auto,im,wanted)
        cache.add(im,cards)
        auto.emit(f'扫描第 {page+1} 屏 · 已识别 {len(cache.locations)} 名角色')
        if slide356(auto,False):break
    else:raise RuntimeError('未找到角色栏末尾，请重新扫描')
    auto.read()
    auto.check()
    if not cache.locations:raise RuntimeError('未识别到角色，请检查上阵页和「全部」筛选')
    auto.rack.pages,auto.rack.locations=cache.pages,cache.locations
    auto.emit(f'扫描完成 · {len(cache.locations)} 名角色 · {time.monotonic()-started:.1f} 秒')
    auto.stage=None

def manual_scan(session,stop,emit,rack):
    if session.observe:raise RuntimeError('仅观察模式不会滑动角色栏')
    auto=Auto(session,stop,emit,time.monotonic()+180,rack)
    try:scan_rack(auto)
    finally:auto.ocr.close()

class Auto:
    def __init__(self,session,stop,emit,until,rack=None):
        self.rack=rack if rack is not None else RackCache()
        binding=(session.hwnd,session.pid,session.box())
        if self.rack.binding!=binding:
            self.rack.pages=[]
            self.rack.locations={}
            self.rack.binding=binding
        self.session=session
        self.stop=stop
        self.emit=emit
        self.until=until
        self.ocr=OfflineOcr()
        self.detector=Detector(self.ocr)
        self.portraits=Portraits(ROOT)
        self.sprites=family_by_sprite()
        self.tried={}
        self.verified_layout=None
        self.stage=None
        self.cleared=False
        self.icons={k:_icon(k) for k in ('all','formation')}
        self.rack_frame=None

    def check(self):
        if self.stop.is_set() or time.monotonic()>=self.until:raise RuntimeError('换阵中止')

    def read(self,count=15):
        self.check()
        raw=native(self.session)
        im=canonical(raw)
        stage,g=badge(raw,self.detector,im)
        if self.stage and self.stage!=stage:raise RuntimeError('关卡变化，停止换阵')
        self.stage=stage
        if not locate(g,self.icons['formation'],(15,424,136,471),.78,lit=True) or not locate(g,self.icons['all'],(0,622,86,690),.80,lit=True):
            raise RuntimeError('请保持上阵页并选择「全部」')
        texts=self.ocr.read([('en-US',g[435:462,114:161]),('en-US',g[438:458,112:164])])
        values={int(m[1]) for t in texts if (m:=re.fullmatch(r'(\d{1,2})/15',''.join(t.split())))}
        if values!={count}:raise RuntimeError(f'未核实上阵人数 {count}/15，暂停换阵')
        # Keep only the source for this exact normalized frame. Native card
        # outlines and artwork survive fractional DPI resampling better.
        self.rack_frame=(im,raw)
        return im,g

    def move(self,point,end=None,*,settle=.68):
        self.check()
        box=self.session.box()
        self.session.gesture(*to_client(box,point),None if end is None else to_client(box,end))
        self.stop.wait(settle)

    def prepare(self):
        if self.rack.pages:return False
        scan_rack(self)
        return True

    def apply(self):
        started=time.monotonic()
        self.stage=None
        self.read()
        result=run356(self)
        self.emit(f'本次换阵总耗时 {time.monotonic()-started:.1f} 秒')
        return result

def slot356(index):
    return 105+36*(index%5),174+36*(index//5)

def _card_columns(im):
    gray=cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)
    h,width=gray.shape
    rows=[gray[round((y+8)*h/622):round((y+54)*h/622)] for y in (385,449)]
    edges=np.flatnonzero(np.minimum(*[(row<76).mean(axis=0) for row in rows])>.86)
    edges=np.unique(np.rint(edges*356/width).astype(int))
    spans=[]
    for v in edges:
        x=int(v)
        if not 7<=x<=296 or (spans and x-spans[-1]<52):continue
        if any(49<=r-x<=52 for r in edges) and any(56<=abs(x-r)<=59 for r in edges):
            spans.append(x)
    if spans and spans[0] in (66,67,68):spans.insert(0,10)
    return spans

def cards356(auto,im,wanted):
    pair=getattr(auto,'rack_frame',None)
    raw=pair[1] if isinstance(pair,tuple) and pair[0] is im and pair[1].shape[1]>356 else im
    h,width=raw.shape[:2]
    spans=_card_columns(raw)
    sprites={k:v for k,v in auto.sprites.items() if v in wanted}
    result={}
    for x in spans:
        for y in (385,449):
            auto.check()
            for l,t,r,b in ((2,5,49,54),(1,1,51,60),(4,11,48,52)):
                crop=raw[round((y+t)*h/622):round((y+b)*h/622),
                         round((x+l)*width/356):round((x+r)*width/356)]
                best=auto.portraits.identify(crop,sprites)
                if best:
                    verify=best if len(sprites)==len(auto.sprites) else auto.portraits.identify(crop,auto.sprites)
                    if verify and verify[0]==best[0]:
                        result[best[0]]=(x+25,y+31)
                        if len(result)==len(wanted):return result
                        break
    return result

def replace356(auto,im,family,pos,cell):
    x,y=pos
    fresh,_=auto.read()
    if diff(im[y-16:y+14,x-17:x+17],fresh[y-16:y+14,x-17:x+17])>9:
        auto.stop.wait(.45)
        fresh,_=auto.read()
        pos=cards356(auto,fresh,{family}).get(family)
        if not pos:raise RuntimeError('卡片已移动，未能重新定位')
        x,y=pos
        latest,_=auto.read()
        if diff(fresh[y-12:y+10,x-15:x+15],latest[y-12:y+10,x-15:x+15])>15:
            raise RuntimeError('卡片仍在移动')
        fresh=latest
    if card_selected(fresh,pos):
        raise RuntimeError('来源卡片状态变化')
    px,py=slot356(cell)
    auto.move(pos,(px,py))
    after,_=auto.read()
    if not card_selected(after,pos) or diff(fresh[py-14:py+14,px-14:px+14],after[py-14:py+14,px-14:px+14])<32:
        raise RuntimeError('未确认原位替换，请检查阵容')
    auto.emit(f'已替换第 {cell//5+1} 行第 {cell%5+1} 列 · {backup_name(family)}')
    return after


# Full teams can be edited in place after verifying the board or all individual slots.
from engine import DATA
LAYOUTS=DATA/'formation_test'
BUNDLED_LAYOUTS=Path(__file__).parent/'data'/'formation_test'

def record356(auto,board):
    frames=[]
    for i in range(58):
        auto.check()
        im=canonical(native(auto.session))
        frames.append(im[155:337,84:270].copy())
        auto.stop.wait(.043)
    auto.read()
    LAYOUTS.mkdir(parents=True,exist_ok=True)
    out=LAYOUTS/f'board-{time.time_ns()}.npz'
    np.savez_compressed(out,frames=frames,board=json.dumps(board))

def sprite_scores(current,reference):
    """Count co-located, similarly coloured detail across paired animation phases.
    Flat ground contributes no votes. Normalizing by the larger edge count
    penalizes an unrelated silhouette and the floor rejects tiny fragments.
    """
    def edges(images):
        gray=images.mean(axis=3,dtype=np.float32)
        x=np.abs(np.diff(gray,axis=2,prepend=gray[:,:,:1]))
        y=np.abs(np.diff(gray,axis=1,prepend=gray[:,:1,:]))
        return np.maximum(x,y)>24
    a,b=edges(current),edges(reference)
    delta=np.abs(current.astype(np.int16)-reference).sum(axis=3)
    matched=(a & b & (delta<72)).sum(axis=(1,2))
    total=np.maximum(a.sum(axis=(1,2)),b.sum(axis=(1,2)))
    return matched/np.maximum(140,total)

def sprite_match(current,reference):
    return np.count_nonzero(sprite_scores(current,reference)>=.48)>=np.ceil(len(current)*.5)

def board_matches(refs,frames,full_board=None):
    # identify356 has just verified 15/15. On a full board the 15 occupied
    # positions determine the ten empty positions, even across chapter skins.
    if full_board is not None and not valid_board(full_board):return False
    # Compare the same slot across animation phases. Scaling shifts sharp
    # outlines, so require both the softened colors and a raw detail bound.
    def smooth(batch):
        return np.array([cv2.GaussianBlur(f,(5,5),1.1) for f in batch])
    soft_refs,soft_frames=smooth(refs),smooth(frames)
    for i in range(25):
        if full_board is not None and full_board[i] is None:continue
        x,y=slot356(i)
        ys,xs=slice(y-168,y-142),slice(x-97,x-71)
        def distances(a,b):
            a=a[:,ys,xs].astype(np.float32).reshape(len(a),-1)
            b=b[:,ys,xs].astype(np.float32).reshape(len(b),-1)
            dist,idx=cv2.batchDistance(a,b,cv2.CV_32F,normType=cv2.NORM_L1,K=1)
            return dist[:,0]/a.shape[1],idx[:,0]
        best,raw_idx=distances(frames,refs)
        if best.min()<=16 and np.percentile(best,20)<=26:continue
        best,idx=distances(soft_frames,soft_refs)
        detail=np.abs(frames[:,ys,xs].astype(np.int16)-refs[idx,ys,xs]).mean(axis=(1,2,3))
        best[detail>42]=np.inf
        if best.min()>20 or np.count_nonzero(best<=24)<np.ceil(len(best)*.2):
            if full_board is None or not sprite_match(frames[:,ys,xs],refs[raw_idx,ys,xs]):
                return False
    return True

def slot_images(frames,i,dx=0,dy=0):
    x,y=slot356(i)
    x+=dx
    y+=dy
    return frames[:,y-168:y-142,x-97:x-71]

def valid_board(board):
    return (len(board)==25 and board.count(None)==10 and
            len(set(board)-{None})==15 and all(k is None or isinstance(k,str) and k for k in board))

def add_slot_samples(samples,board,frames):
    # Keep several animation phases, limiting storage per family.
    for i,family in enumerate(board):
        group=samples.setdefault(family,[])
        if len(group)<12:
            group.append(slot_images(frames[::3],i).copy())

@lru_cache(maxsize=1024)
def _sprite_faces(sprite,full):
    """Reference artwork is local, including forms absent from saved boards."""
    path=ROOT/'sprites'/(sprite+'.png')
    if not path.is_file():return ()
    icon=cv2.imdecode(np.frombuffer(path.read_bytes(),np.uint8),cv2.IMREAD_UNCHANGED)
    if icon is None or icon.ndim!=3 or icon.shape[2]!=4:return ()
    faces=[]
    sizes=range(32,55,2) if full else range(34,55,4)
    for size in sizes:
        scaled=cv2.resize(icon,(size,size),interpolation=cv2.INTER_AREA)
        start=size//2-13
        crop=scaled[start:start+26,start:start+26]
        face=crop[:,:,:3].copy()
        face[crop[:,:,3]<100]=128
        faces.append(face if full else cv2.resize(face,(13,13),interpolation=cv2.INTER_AREA))
    return tuple(faces)

def _rank_sprites(tiles,check,shortlist=None):
    # Stack frames to run one match per template. Only take windows entirely
    # inside a frame, near the slot centre, never across two frames or slots.
    n=len(tiles)
    full=shortlist is not None
    strip=tiles.reshape(-1,42,3)
    if not full:strip=cv2.resize(strip,(21,21*n),interpolation=cv2.INTER_AREA)
    step=42 if full else 21
    rows=np.arange(n)[:,None]*step+np.arange(17 if full else 9)
    cols=slice(2,15) if full else slice(1,8)
    votes={}
    for sprite,family in family_by_sprite().items():
        if full and family not in shortlist:continue
        check()
        for face in _sprite_faces(sprite,full):
            scores=cv2.matchTemplate(strip,face,cv2.TM_CCOEFF_NORMED)
            per_frame=scores[rows,cols].max(axis=(1,2))
            votes[family]=np.maximum(votes.get(family,0.),per_frame)
    return sorted(((float(np.median(v)),k,v) for k,v in votes.items()),
                  key=lambda row:row[0],reverse=True)

def recognize_sprite(frames,i,check):
    x,y=slot356(i)
    padded=np.pad(frames[::3],((0,0),(4,4),(4,4),(0,0)),mode='edge')
    tiles=padded[:,y-155-17:y-155+25,x-84-17:x-84+25]
    if len(tiles)<5:return None
    coarse=_rank_sprites(tiles,check)
    if len(coarse)<2 or coarse[0][0]<.46 or coarse[0][0]-coarse[1][0]<.08:return None
    fine=_rank_sprites(tiles,check,{r[1] for r in coarse[:5]})
    if len(fine)<2:return None
    score,family,values=fine[0]
    if family!=coarse[0][1] or score<.42 or score-fine[1][0]<.10:return None
    rivals=np.maximum.reduce([r[2] for r in fine[1:]])
    if np.count_nonzero((values>=.39)&(values-rivals>=.06))<np.ceil(.625*len(tiles)):return None
    return family

def recognize_slots(frames,library,check,emit=None):
    # Try a fixed offset first. Only a failed centre match pays for
    # alignment. Gesture coordinates never change.
    def features(batch):
        return np.stack([cv2.resize(im,(9,9),interpolation=cv2.INTER_AREA)
                         for im in batch]).reshape(len(batch),-1).astype(np.float32)
    if len(library)<2:raise RuntimeError('角色样本不足，保留原阵')
    refs={f:features(images) for f,images in library.items()}

    def rank(batch):
        flat=features(batch.reshape(-1,26,26,3))
        ranks=[]
        for family,ref in refs.items():
            check()
            d,idx=cv2.batchDistance(flat,ref,cv2.CV_32F,normType=cv2.NORM_L1,K=1)
            scores=d.reshape(len(batch),len(frames))/flat.shape[1]
            ranks.append((family,np.percentile(scores,20,axis=1),idx.reshape(scores.shape),scores))
        return ranks

    def verified(batch,entry,index,limit,ratio,shape=False):
        family,dist,idx,scores=entry
        if dist[index]>limit:return False
        current=batch[index]
        matches=library[family][idx[index]]
        detail=np.abs(current.astype(np.int16)-matches).mean(axis=(1,2,3))
        good=(scores[index]<=23)&(detail<=42)
        if shape:
            # Confirm the light/dark pattern without depending on mean terrain
            # brightness. Flat or unrelated patches must not validate a unit.
            def centered(images):
                gray=images.mean(axis=3,dtype=np.float32)
                return gray-gray.mean(axis=(1,2),keepdims=True)
            a,b=centered(current),centered(matches)
            scale=np.sqrt((a*a).sum((1,2))*(b*b).sum((1,2)))
            good&=(a*b).sum((1,2))>=.68*np.maximum(scale,1)
        return good.sum()>=np.ceil(len(frames)*ratio)

    def aligned(i,expected):
        batch=np.stack([slot_images(frames,i,dx,dy)
                        for dy in range(-2,3) for dx in range(-3,4)])
        # Compare each family at its own best offset, not just the winner's.
        best,*others=sorted(rank(batch),key=lambda r:r[1].min())
        j=int(best[1].argmin())
        margin=others[0][1].min()-best[1][j]
        if best[0]!=expected or margin<7:return False
        if verified(batch,best,j,16,.4):return True
        if margin>=12 and verified(batch,best,j,20,.5,shape=True):return True
        # Animated poses may move several pixels during a sample. Accept a
        # changing local offset only when the same family wins decisively in
        # every frame, and validate the strongest poses against raw detail.
        if len(frames)<10 or margin<15:return False
        offsets=best[3].argmin(axis=0)
        rows=np.arange(len(frames))
        scores=best[3][offsets,rows]
        rivals=np.minimum.reduce([entry[3].min(axis=0) for entry in others])
        if np.any(rivals-scores<7) or np.median(rivals-scores)<10:return False
        moving=(best[0],[np.percentile(scores,20)],best[2][offsets,rows][None],scores[None])
        return verified(batch[offsets,rows][None],moving,0,23,.20,shape=True)

    current=np.stack([slot_images(frames,i) for i in range(25)])
    ranks=rank(current)
    result=[None]*25
    uncertain=[]
    detailed=current.std(axis=(2,3)).mean(axis=(1,2))>35
    top=[sorted(ranks,key=lambda r:r[1][i])[:2] for i in range(25)]
    for i,(first,second) in enumerate(top):
        # Empty samples can veto a character but need no positive colour match.
        # Never fill holes by guessing the top 15 scores.
        if first[0] is None:continue
        margin=second[1][i]-first[1][i]
        ok=margin>=7 and verified(current,first,i,21,.2)
        if ok or ((detailed[i] or first[1][i]<30) and aligned(i,first[0])):
            result[i]=first[0]
        else:
            uncertain.append((not detailed[i],first[1][i],i))

    # A different floor colour can make the correct unit lose the initial
    # 9x9 ranking. Compare all families at their nearest animation phases.
    # Never resolve an actually ambiguous strong colour match this way.
    if result.count(None)>10:
        for i,tile in enumerate(current):
            if result[i] is not None or not detailed[i]:continue
            check()
            first,second=top[i]
            if first[1][i]<=21 and second[1][i]-first[1][i]<7:continue
            votes=[]
            for family,_,idx,_ in ranks:
                scores=sprite_scores(tile,library[family][idx[i]])
                votes.append((float(np.median(scores)),family))
            best,runner=sorted(votes,key=lambda pair:pair[0],reverse=True)[:2]
            if best[0]>=.50 and best[0]-runner[0]>=.14:
                result[i]=best[1]

    # Use the artwork only to resolve genuinely unknown appearances. Strong
    # but ambiguous saved references must remain ambiguous. Never eliminate
    # rivals based on guide membership or force a full team.
    if result.count(None)>10:
        pending=[i for i,(first,_) in enumerate(top)
                 if result[i] is None and detailed[i] and first[1][i]>21]
        if pending and emit:emit(f'正在用角色图标核对 {len(pending)} 格')
        for i in pending:
            result[i]=recognize_sprite(frames,i,check)
    uncertain=[i for _,_,i in sorted(uncertain) if result[i] is None]
    if not valid_board(result):
        count=25-result.count(None)
        if count<15 and uncertain:
            positions='、'.join(f'第 {i//5+1} 行第 {i%5+1} 列' for i in uncertain[:15-count])
            raise RuntimeError(f'{positions}未认清，已确认 {count}/15，保留原阵')
        raise RuntimeError(f'未核实 15 名不同角色（识别到 {count} 个位置），保留原阵')
    return result

def identify356(auto):
    frames=[]
    for i in range(22):
        auto.check()
        frames.append(canonical(native(auto.session))[155:337,84:270].copy())
        auto.stop.wait(.066)
    auto.read()
    frames=np.asarray(frames)
    # Before dragging, validate a fresh burst against the previous verified
    # layout. Store an immutable copy because run356 mutates its working board.
    saved=getattr(auto,'verified_layout',None)
    if isinstance(saved,tuple) and saved[0]==auto.stage and board_matches(saved[2],frames,saved[1]):
        return list(saved[1])
    def remember(board):
        auto.verified_layout=(auto.stage,tuple(board),frames)
        return board
    def records():
        paths=set(LAYOUTS.glob('board-*.npz')) | set(BUNDLED_LAYOUTS.glob('board-*.npz'))
        for path in sorted(paths,key=lambda p:p.name,reverse=True):
            auto.check()
            with np.load(path,allow_pickle=False) as z:
                board=json.loads(str(z['board']))
                if valid_board(board):yield board,z['frames']
    # Retain only small slot crops while checking known whole layouts.
    samples={}
    for board,refs in records():
        if board_matches(refs,frames,board):return remember(board)
        add_slot_samples(samples,board,refs)
    auto.emit('正在逐格核对当前阵容')
    library={k:np.concatenate(group) for k,group in samples.items()}
    board=recognize_slots(frames,library,auto.check,auto.emit)
    auto.read()
    return remember(board)

def plan356(board,goal):
    current=list(board)
    moves=[]
    if len(board)!=25 or len(goal)!=25 or board.count(None)!=goal.count(None):
        raise ValueError('换阵前后棋盘格数和人数必须一致')
    if any(len(set(b)-{None})!=sum(v is not None for v in b) for b in (board,goal)):
        raise ValueError('棋盘存在重复角色')
    def swap(src,dst):
        moves.append((src,dst))
        current[src],current[dst]=current[dst],current[src]
    # Follow empty destinations first so an outgoing unit need not move twice.
    for empty_first in (True,False):
        while True:
            dst=next((i for i,v in enumerate(goal) if v and v in current
                      and v!=current[i] and (not empty_first or current[i] is None)),None)
            if dst is None:break
            swap(current.index(goal[dst]),dst)
    holes=[j for j,k in enumerate(current) if k is None and goal[j] is not None]
    for src,v in enumerate(goal):
        if v is None and current[src] is not None:swap(src,holes.pop())
    return moves,{v:i for i,v in enumerate(goal) if v and current[i]!=v}

def rack_same(a,b):
    return all(diff(a[y:y+26,12:342],b[y:y+26,12:342])<10 for y in (404,468))

def slide356(auto,left):
    before,_=auto.read()
    auto.move((90,416) if left else (248,416),(248,416) if left else (90,416),settle=.28)
    last=canonical(native(auto.session))
    stable=0
    for _ in range(32):
        auto.check()
        auto.stop.wait(.115)
        now=canonical(native(auto.session))
        stable=stable+1 if rack_same(now,last) else 0
        if stable>=2:return rack_same(now,before)
        last=now
    raise RuntimeError('角色栏未停稳')

def rack_pages(auto,left):
    # Start at the current page. Reverse once at the edge, including if a
    # swipe did not move. Never trust an old coordinate for a new action.
    yield left
    for direction in (left,not left):
        for _ in range(24):
            if slide356(auto,direction):break
            yield direction
        else:raise RuntimeError('角色栏超出扫描范围')

def replacement_pages(auto,left,missing,cache):
    if cache is None:
        yield from rack_pages(auto,left)
        return
    # Turn around as soon as all remaining targets are behind us. If the order
    # changed, one bounded sweep is still available without trusting old points.
    direction=left
    turned=False
    for _ in range(49):
        yield direction
        if not missing:return
        if not turned:
            im,_=auto.read()
            pos=cache.position(im)
            if pos is not None and all(f in cache.locations for f in missing):
                pages=[p for f in missing for p in cache.locations[f]]
                if (direction and min(pages)>pos) or (not direction and max(pages)<pos):
                    direction=not direction
                    turned=True
        if slide356(auto,direction):
            if turned:break
            direction=not direction
            turned=True
    if missing:
        auto.emit('未在记忆位置找到角色，重新查找')
        yield from rack_pages(auto,not direction)

def move_checked(auto,src,dst):
    before,_=auto.read()
    auto.move(slot356(src),slot356(dst),settle=.26)
    for delay in (0,.19,.25):
        if delay:auto.stop.wait(delay)
        after,_=auto.read()
        for j in (src,dst):
            x,y=slot356(j)
            if diff(before[y-14:y+14,x-14:x+14],after[y-14:y+14,x-14:x+14])<30:
                break
        else:return
    raise RuntimeError('未确认场内移动')

def complete_board(board,key):
    """Keep the guide intact and use one already deployed extra for a vacant slot."""
    if len(key)!=25 or key.count(None)!=11 or len(set(key)-{None})!=14:
        raise ValueError('攻略站位不完整')
    options=[]
    for src,family in enumerate(board):
        if not family or family in key:continue
        for dst,unit in enumerate(key):
            if unit:continue
            goal=key[:dst]+(family,)+key[dst+1:]
            moves,_=plan356(board,goal)
            distance=abs(src//5-(dst//5))+abs(src%5-dst%5)
            # Prefer leaving an extra in place, then avoid a new front line.
            rank=(src!=dst,dst//5==0,len(moves),distance,-(dst//5),dst,src)
            options.append((rank,goal,family,dst))
    if not options:raise RuntimeError('未找到可补位的在场角色，保留原阵')
    _,goal,family,dst=min(options)
    return goal,family,dst

def candidate_boards(stage,board,seen):
    entries=guides(stage)
    if not entries:raise RuntimeError(f'{stage[0]}-{stage[1]} 暂无攻略，保留原阵')
    candidates=[]
    used=set(seen)
    for size in (15,14):
        for number,guide in enumerate(entries,1):
            if len(guide.units)!=size:continue
            goal=guide.key
            fill=None
            if size==14:
                if any(all(not unit or prev[i]==unit for i,unit in enumerate(goal)) for prev in seen):
                    continue
                goal,family,dst=complete_board(board,goal)
                fill=(family,dst)
            if goal not in used:
                candidates.append((number,goal,fill))
                used.add(goal)
    if not candidates:
        raise RuntimeError(f'{stage[0]}-{stage[1]} 的 {len(entries)} 套攻略均已试过，暂停推关')
    return candidates

def run356(auto):
    board=identify356(auto)
    seen=auto.tried.setdefault(auto.stage,set())
    seen.add(tuple(board))
    candidates=candidate_boards(auto.stage,board,seen)
    entries=guides(auto.stage)
    started=time.monotonic()
    slides=0
    direction=False
    rack=getattr(auto,'rack',None)
    cached=isinstance(rack,RackCache) and bool(rack.pages)
    use_cache=False
    for number,goal,fill in candidates:
        if fill:
            family,dst=fill
            auto.emit(f'14 人攻略 · 保留{backup_name(family)}，补在第 {dst//5+1} 行第 {dst%5+1} 列')
        moves,missing=plan356(board,goal)
        auto.emit(f'{source_name(entries[number-1].url)} · 方案 {number}，需替换 {len(missing)} 名角色')
        pending=set(missing)
        if pending:
            auto.portraits.load(auto.sprites,cached_only=True)
            if cached:
                im,_=auto.read()
                left=rack.direction(im,pending)
                if left is not None:
                    direction=not left
                    use_cache=True
                    auto.emit(f'已记住 {len(pending)} 名替补，按位置查找')
                    break
                auto.emit('角色位置有变化，重新核对所需替补')
            for direction in rack_pages(auto,False):
                slides+=1
                im,_=auto.read()
                for f,p in cards356(auto,im,pending).items():
                    if not card_selected(im,p):
                        pending.discard(f)
                        if cached:rack.remember(im,{f:p})
                if not pending:break
        if not pending:break
    else:raise RuntimeError('未核齐可用阵容，保留原阵')
    auto.emit(f'核齐耗时 {time.monotonic()-started:.1f} 秒，检查 {slides} 页，计划移动 {len(moves)} 次')
    if identify356(auto)!=board:raise RuntimeError('阵容有变化')
    auto.cleared=True
    moving=time.monotonic()
    for src,dst in moves:
        move_checked(auto,src,dst)
        board[src],board[dst]=board[dst],board[src]
        auto.emit(f'场内移动 {src+1} → {dst+1}')
    auto.emit(f'场内移动耗时 {time.monotonic()-moving:.1f} 秒')
    replacing=time.monotonic()
    if missing:
        for _ in replacement_pages(auto,not direction,missing,rack if use_cache else None):
            while missing:
                im,_=auto.read()
                cards=cards356(auto,im,missing)
                if not cards:break
                f=next(iter(cards))
                if cached:rack.remember(im,cards)
                replace356(auto,im,f,cards[f],missing[f])
                board[missing.pop(f)]=f
            if not missing:break
    if missing or tuple(board)!=goal:raise RuntimeError('未确认全部站位')
    auto.read()
    auto.emit(f'替补上阵耗时 {time.monotonic()-replacing:.1f} 秒')
    record356(auto,board)
    auto.cleared=False
    seen.add(goal)
    auto.emit(f'方案 {number} 操作完成，15/15')
    return auto.stage
