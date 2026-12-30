# SPDX-License-Identifier: GPL-3.0-only
"""Read each frame afresh; inventory silhouettes supply uncollected counts."""
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
import cv2
from .inventory import Inventory, detect_inventory
from .vision import Board, detect
from .solver import solve
from .viewport import game_viewport


@dataclass
class Scene:
    inventory: Inventory
    board: Board
    cells: list
    remaining: list
    key: str
    certain: list
    evidence_key: str
    viewport: tuple | None = None


class RecognitionIssue(ValueError):
    def __init__(self,message,inventory=None,board=None,stage='board'):
        super().__init__(message)
        self.inventory=inventory;self.board=board;self.stage=stage


def summary(inventory):
    # The two 2x2 covers have indistinguishable silhouettes at small sizes.
    names = {'console': '游戏机', 'cola': '可乐', 'trumpet': '喇叭', 'radio': '收音机',
             'zine': '画册', 'magazine': '画册', 'tv': '电视机', 'cyberlimb': '枪形宝藏',
             'syringe': '注射器', 'spaceship': '飞船', 'statue': '雕像'}
    grouped = Counter((names.get(obj.get('type'), '宝藏'), *obj['size'])
                      for obj in inventory.objects)
    parts = [f'{name}（{w}x{h}）x{count}' for (name,w,h),count in grouped.items()]
    if inventory.unknown:
        parts.append(f'{len(inventory.unknown)} 件待确认')
    return ' · '.join(parts) or '无未收集宝藏'


def analyse(image,on_inventory=None):
    if image is None or image.ndim != 3 or image.shape[2] < 3 or min(image.shape[:2]) < 64:
        raise RecognitionIssue('请打开完整的寻宝页面。',stage='inventory')
    viewport=game_viewport(image)
    vx,vy,vw,vh=viewport
    surface=image[vy:vy+vh,vx:vx+vw]
    try:inv=detect_inventory(surface)
    except ValueError as exc:raise RecognitionIssue('请打开寻宝页面，或反馈截图。',stage='inventory') from exc
    inv.box=(inv.box[0]+vx,inv.box[1]+vy,*inv.box[2:])
    for obj in inv.objects+inv.unknown:
        obj['box'][0]+=vx;obj['box'][1]+=vy
    if on_inventory:on_inventory(inv)
    if inv.unknown:raise RecognitionIssue('上方宝藏暂未完整识别，请反馈截图。',inv,stage='inventory')
    try:board=detect(surface)
    except ValueError as exc:raise RecognitionIssue('棋盘显示不完整，请关闭微信侧栏后继续。' if vx else '下方棋盘暂未识别，请玩家点击或反馈截图。',inv) from exc
    board.box=(board.box[0]+vx,board.box[1]+vy,*board.box[2:])
    if '!' in board.cells:
        ids=[f'{i//board.n+1}行{i%board.n+1}列' for i,c in enumerate(board.cells) if c=='!']
        raise RecognitionIssue('请玩家点击或反馈截图。待确认：'+'、'.join(ids),inv,board)
    cells=list(board.cells);remaining=[dict(p) for p in inv.remaining];certain=[];located=set()
    for proposal in board.located_proposals:
        ids=proposal['cells']
        identity=(proposal['w'],proposal['h'],tuple(sorted(ids)))
        if identity in located:continue
        located.add(identity)
        p=next((p for p in remaining if (p['w'],p['h'])==(proposal['w'],proposal['h']) and p['count']>0),None)
        if p is None or any(cells[i] not in '?H' for i in ids):raise RecognitionIssue('当前图案无法确认，请玩家点击或反馈截图。',inv,board)
        for i in ids:
            if cells[i]=='?':cells[i]='K';certain.append(i)
            else:cells[i]='D'
        p['count']-=1
    # State includes the board geometry, so dragging/resizing invalidates old clicks.
    payload=[board.n,board.box,cells,remaining,inv.stage]
    key=hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()
    # A flickering title, inferred footprint or inventory is not proof that
    # the game has accepted a click. Only a newly opened/closed tile is.
    evidence_key=''.join('?' if c=='?' else '.' for c in board.cells)
    return Scene(inv,board,cells,remaining,key,certain,evidence_key,viewport)


def calculate(scene, stop=None):
    result=solve(scene.board.n,scene.remaining,['.' if c in 'KD' else c for c in scene.cells],stop=stop)
    if not result.total:raise RecognitionIssue('当前画面无法计算，请玩家点击或反馈截图。',scene.inventory,scene.board)
    return result


def recommend(scene,result):
    # A visually determined footprint is stronger evidence than a marginal estimate.
    if scene.certain:return scene.certain[0],1.0,'图案朝向已确定'
    if result.best:
        i=result.best[0]
        return i,result.probabilities[i],'合法布局中的最高命中概率'
    if not any(p['count'] for p in scene.remaining):return None,0,'本关宝藏已全部收集'
    return None,0,'没有可靠的可挖格'


def fingerprint(image,scene):
    x,y,w,h=scene.board.box
    board=cv2.cvtColor(image[y:y+h,x:x+w],cv2.COLOR_BGR2GRAY)
    return cv2.resize(board,(80,80),interpolation=cv2.INTER_AREA)


class Stability:
    def __init__(self,frames=3):
        self.required=frames;self.clear()

    def clear(self):
        self.key=None;self.image=None;self.count=0

    def observe(self,scene,image):
        diff=999 if self.image is None else float(cv2.absdiff(image,self.image).mean())
        self.count=self.count+1 if self.key==scene.key and diff<2.5 else 1
        self.key=scene.key;self.image=image.copy()
        return self.count>=self.required


class ActionGate:
    """At most one paid click until a changed, stable scene acknowledges it."""
    def __init__(self,limit=10):
        self.limit=limit;self.sent=0;self.pending=None;self.at=0

    def check(self,key,now):
        if self.pending is not None:
            if key==self.pending:
                if now-self.at>8:raise ValueError('点击后 8 秒未确认棋盘变化，已暂停以免重复扣镐。')
                return False
            if now-self.at<1.2:return False
            self.pending=None
        if self.sent>=self.limit:raise ValueError(f'已达到本次{self.limit}次点击上限')
        return True

    def commit(self,key,now):
        self.pending=key;self.at=now;self.sent+=1
