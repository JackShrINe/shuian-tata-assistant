# SPDX-License-Identifier: GPL-3.0-only
"""Independent exact rectangle-layout counter; no screenshot or input side effects.

Uniformity is a modelling assumption, not a statement about the game's RNG.
Cells: ? unknown, . confirmed empty, H confirmed treasure fragment.
Fully located footprints can be blocked as empty after subtracting their pieces.
"""
from dataclasses import dataclass
from functools import lru_cache
from collections import defaultdict
import time


@dataclass
class Result:
    total: int
    probabilities: list
    best: list
    states: int
    elapsed: float


class SolveLimit(RuntimeError):
    pass


def solve(n, pieces, cells=None, seconds=8, state_limit=500000, stop=None):
    if n not in range(2, 9):
        raise ValueError('棋盘边长应为2～8')
    cells = list('?' * (n*n) if cells is None else cells)
    if len(cells) != n*n or any(c not in '?.H' for c in cells):
        raise ValueError('棋盘状态无效')
    merged = defaultdict(int)
    for p in pieces:
        w,h,c = p['w'],p['h'],p['count']
        if any(type(v) is not int for v in (w,h,c)) or min(w,h)<1 or max(w,h)>n or c<0:
            raise ValueError('宝藏尺寸或数量无效')
        if c: merged[tuple(sorted((w,h)))] += c
    dims = sorted(merged)
    counts = tuple(merged[d] for d in dims)
    if sum(w*h*c for (w,h),c in zip(dims,counts)) > cells.count('?')+cells.count('H'):
        return Result(0,[0.0]*(n*n),[],0,0)
    empty = sum(1<<i for i,c in enumerate(cells) if c=='.')
    hits = sum(1<<i for i,c in enumerate(cells) if c=='H')
    placements = [[] for _ in cells]
    for i in range(n*n):
        y,x=divmod(i,n)
        for k,(w,h) in enumerate(dims):
            for a,b in sorted({(w,h),(h,w)}):
                if x+a<=n and y+b<=n:
                    absolute=sum(1<<((y+dy)*n+x+dx) for dy in range(b) for dx in range(a))
                    if not absolute&empty:
                        placements[i].append((k,absolute>>i,absolute))
    started=time.perf_counter(); visited=0

    def guard():
        if stop is not None and stop.is_set():
            raise SolveLimit('已停止计算。')
        if time.perf_counter()-started>seconds:
            raise SolveLimit('计算超时，请手动挖开一格后重试。')

    def canonical(i,mask,remaining):
        # Deterministic occupied/empty runs carry no choice. Merge them before caching.
        while i<n*n and ((mask&1) or cells[i]=='.'):
            i+=1;mask>>=1
        return i,mask,remaining

    def edges(i,mask,remaining):
        if mask&1:
            yield canonical(i+1,mask>>1,remaining),0
            return
        if not hits&(1<<i):
            yield canonical(i+1,mask>>1,remaining),0
        for k,relative,absolute in placements[i]:
            if remaining[k] and not mask&relative:
                rest=list(remaining);rest[k]-=1
                yield canonical(i+1,(mask|relative)>>1,tuple(rest)),absolute

    @lru_cache(None)
    def count(i,mask,remaining):
        nonlocal visited
        visited+=1
        if visited>state_limit: raise SolveLimit('可行布局过多，请手动挖开一格后重试。')
        if visited%512==0: guard()
        if i==n*n:
            return int(not mask and not any(remaining))
        area=sum(w*h*c for (w,h),c in zip(dims,remaining))
        if area+mask.bit_count()+(empty>>i).bit_count()>n*n-i: return 0
        if ((hits>>i)&~mask).bit_count()>area:return 0
        if area==0:return 1
        return sum(count(*child) for child,_ in edges(i,mask,remaining))

    guard()
    initial=canonical(0,0,counts)
    total=count(*initial)
    coverage=[0]*(n*n)
    if total:
        layers=[defaultdict(int) for _ in range(n*n+1)]
        layers[initial[0]][initial]=1
        for index in range(n*n):
            guard()
            for j,(state,prefix) in enumerate(layers[index].items()):
                if j%512==511:guard()
                if not any(state[2]):continue
                for child,absolute in edges(*state):
                    suffix=count(*child)
                    if not suffix: continue
                    layers[child[0]][child]+=prefix
                    weight=prefix*suffix
                    while absolute:
                        bit=absolute&-absolute
                        coverage[bit.bit_length()-1]+=weight
                        absolute-=bit
            layers[index].clear()
        assert sum(coverage)==total*sum(w*h*c for (w,h),c in zip(dims,counts))
        assert all(coverage[i]==total for i,c in enumerate(cells) if c=='H')
    probs=[c/total if total else 0.0 for c in coverage]
    unknown=[i for i,c in enumerate(cells) if c=='?']
    peak=max((coverage[i] for i in unknown),default=0)
    best=[i for i in unknown if coverage[i]==peak] if total and peak else []
    count.cache_clear()
    return Result(total,probs,best,visited,time.perf_counter()-started)
