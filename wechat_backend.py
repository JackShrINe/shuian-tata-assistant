"""WeChat mini-game capture, shared region detection and platform input."""
import ctypes as c
from pathlib import Path
import sys
import time
from PIL import Image
from adb_backend import Session
from visual import BlankFrame, portrait_game_size

if sys.platform == 'win32':
    from ctypes import wintypes as w
    u,g,k=c.windll.user32,c.windll.gdi32,c.windll.kernel32
    for f in (u.GetDC,g.CreateCompatibleDC,g.CreateCompatibleBitmap,g.SelectObject,k.OpenProcess):
        f.restype=w.HANDLE
    u.FindWindowExW.argtypes=[w.HWND,w.HWND,w.LPCWSTR,w.LPCWSTR]
    u.FindWindowExW.restype=w.HWND
    u.ChildWindowFromPointEx.argtypes=[w.HWND,w.POINT,w.UINT]
    u.ChildWindowFromPointEx.restype=w.HWND

def size(hwnd):
    r=w.RECT()
    if not u.GetClientRect(hwnd,c.byref(r)):
        raise RuntimeError('窗口已关闭')
    return r.right,r.bottom

def capture(hwnd):
    width,height=size(hwnd)
    if width<100 or height<180 or width*height>16000000:
        raise RuntimeError('窗口尺寸异常')
    dc=w.HDC(u.GetDC(hwnd))
    mem=w.HDC(g.CreateCompatibleDC(dc))
    bmp=w.HBITMAP(g.CreateCompatibleBitmap(dc,width,height))
    old=w.HANDLE(g.SelectObject(mem,bmp))
    try:
        if not all((dc,mem,bmp,old)) or not u.PrintWindow(hwnd,mem,3):
            raise RuntimeError('微信窗口取图失败')
        g.SelectObject(mem,old)
        info=(c.c_int*10)(40,width,-height,32<<16|1)
        buf=c.create_string_buffer(width*height*4)
        if g.GetDIBits(mem,bmp,0,height,buf,info,0)!=height:
            raise RuntimeError('读取窗口像素失败')
        im=Image.frombytes('RGB',(width,height),buf.raw,'raw','BGRX')
        lo,hi=im.crop((width//5,height//5,width*4//5,height*4//5)).convert('L').getextrema()
        if hi-lo<8:
            raise BlankFrame('游戏区域为空白，请还原微信游戏窗口')
        return im
    finally:
        g.SelectObject(mem,old)
        g.DeleteObject(bmp)
        g.DeleteDC(mem)
        u.ReleaseDC(hwnd,dc)

TITLE='塔塔冒险队'

def identity(hwnd):
    title=c.create_unicode_buffer(256)
    u.GetWindowTextW(hwnd,title,256)
    pid=w.DWORD()
    u.GetWindowThreadProcessId(hwnd,c.byref(pid))
    if title.value!=TITLE or not u.IsWindowVisible(hwnd) or u.IsIconic(hwnd):
        raise RuntimeError('请打开或还原塔塔冒险队微信窗口')
    handle=w.HANDLE(k.OpenProcess(0x1000,False,pid.value))
    try:
        path=c.create_unicode_buffer(1024)
        n=w.DWORD(len(path))
        if not handle or not k.QueryFullProcessImageNameW(handle,0,path,c.byref(n)) or Path(path.value).name.lower()!='wechatappex.exe':
            raise RuntimeError('目标不是微信小程序窗口')
    finally:
        if handle:k.CloseHandle(handle)
    return pid.value

def find():
    matches=[]
    @c.WINFUNCTYPE(w.BOOL,w.HWND,w.LPARAM)
    def visit(hwnd,_):
        cls=c.create_unicode_buffer(128)
        u.GetClassNameW(hwnd,cls,128)
        if cls.value!="Chrome_WidgetWin_0":return True
        title=c.create_unicode_buffer(256)
        u.GetWindowTextW(hwnd,title,256)
        if title.value==TITLE and u.IsWindowVisible(hwnd):
            matches.append(hwnd)
        return True
    u.EnumWindows(visit,0)
    if len(matches)!=1:raise RuntimeError('请仅打开一个塔塔冒险队微信窗口')
    hwnd=matches[0]
    return hwnd,identity(hwnd),size(hwnd)

def post(hwnd,msg,x,y,flags=0):
    if not u.PostMessageW(hwnd,msg,flags,(y<<16)|x):
        raise RuntimeError('发送窗口消息失败，请检查权限')

def _input_target(hwnd,pid,raw_size,start,end):
    """Resolve exactly one receiver. Never post to the separate D3D process."""
    right,bottom=raw_size
    if not u.IsWindowEnabled(hwnd):
        raise RuntimeError('微信游戏窗口暂不可用，请先关闭弹窗')
    if any(not (0<=x<right and 0<=y<bottom) for x,y in (start,end)):
        raise RuntimeError('点击位置超出微信游戏画面，请重新绑定')
    found=set()
    visible=[]
    hidden=False
    dst=0
    while True:
        dst=u.FindWindowExW(hwnd,dst,'Chrome_RenderWidgetHostHWND',None)
        if not dst:break
        if dst in found:raise RuntimeError('微信渲染窗口正在切换，请稍后重试')
        found.add(dst)
        owner=w.DWORD()
        u.GetWindowThreadProcessId(dst,c.byref(owner))
        if owner.value!=pid:
            raise RuntimeError('微信渲染窗口归属异常，请重新绑定')
        origin=w.POINT()
        u.MapWindowPoints(dst,hwnd,c.byref(origin),1)
        width,height=size(dst)
        dx,dy=origin.x,origin.y
        # Chromium rounds parent and child client edges separately at 150% DPI.
        aligned=max(abs(dx),abs(dy),abs(dx+width-right),abs(dy+height-bottom))<=1
        if not u.IsWindowVisible(dst):
            hidden |= aligned
            continue
        if not aligned or not u.IsWindowEnabled(dst):
            raise RuntimeError('微信渲染窗口尺寸或状态异常，请先关闭弹窗并重新绑定')
        visible.append((dst,dx,dy,width,height))
    if len(visible)==1:
        dst,dx,dy,width,height=visible[0]
    elif not visible and hidden:
        # WeChat may keep a hidden, transparent render host while the
        # top-level Chromium window handles input. Check both drag endpoints.
        # CWP_SKIPINVISIBLE | CWP_SKIPTRANSPARENT. A disabled overlay still blocks.
        if any(u.ChildWindowFromPointEx(hwnd,w.POINT(x,y),5)!=hwnd for x,y in (start,end)):
            raise RuntimeError('无法确认微信游戏点击区域，请关闭弹窗或侧栏后重试')
        dst,dx,dy,width,height=hwnd,0,0,right,bottom
    else:
        raise RuntimeError('未找到唯一匹配的微信渲染窗口，请还原游戏窗口并重新绑定')
    for x,y in (start,end):
        if not (0<=x-dx<width and 0<=y-dy<height):
            raise RuntimeError('点击位置超出微信游戏画面，请重新绑定')
    return dst,dx,dy

def auto_region(image):
    """Find the WeChat chrome boundary independently of Windows DPI."""
    import numpy as np
    width,height=image.size
    band=np.asarray(image.convert('L'))[:min(height,180)]
    # Bright skies and high-contrast text inside the game can produce a
    # stronger seam than the toolbar. Prefer a verified neutral-to-colour edge.
    rgb=np.asarray(image.crop((0,0,width,len(band))).convert('RGB'))
    vivid=(rgb.max(axis=2)-rgb.min(axis=2)>25).mean(axis=1)
    colour_edge=None
    for y in range(18,min(len(band)-5,height-179)):
        if (vivid[y]>.18 and vivid[y-4:y].mean()<.06 and vivid[y:y+5].mean()>.20
                and np.mean(vivid[:y]<.08)>.8 and portrait_game_size(width,height-y)):
            colour_edge=y
            break
    # Look for a nearly uniform toolbar (light or dark) above a distinct edge.
    edge=np.mean(np.abs(np.diff(band.astype(float),axis=0)),axis=1)
    candidates=[]
    for y in range(18,min(len(band)-3,height-179)):
        if not portrait_game_size(width,height-y) or edge[y-1]<12:continue
        top=band[:y]
        if np.mean(abs(top.astype(float)-float(np.median(top)))<22)>.70:
            candidates.append((edge[y-1],y))
    if colour_edge and not any(score>=48 and y<=colour_edge for score,y in candidates):
        return [0,colour_edge/height,1,1]
    if candidates:
        y=max(candidates)[1]
        return [0,y/height,1,1]
    if abs(height/width-622/356)<.022:return [0,0,1,1]
    raise ValueError('无法定位微信工具栏，请手动框选完整游戏区域')

def update_region(profile,image):
    rect=profile.get('region')
    if not rect or rect==[0,0,1,1] or profile.get('region_auto'):
        try:region=auto_region(image)
        except ValueError:
            profile.pop('region',None)
            return
        profile.update(region=region,region_auto=True)

class WeChatSession(Session):
    def __init__(self,target,profile,stop):
        super().__init__(None,profile,stop)
        self.hwnd,self.pid,self.raw_size=target
        self.observe=True

    def guard(self,force=False):
        if self.stop.is_set():raise RuntimeError('已停止')
        if identity(self.hwnd)!=self.pid or size(self.hwnd)!=self.raw_size:
            raise RuntimeError('微信窗口或尺寸已改变，请重新绑定并校准')

    def raw_capture(self):
        self.guard()
        start=time.perf_counter()
        im=capture(self.hwnd)
        self.frame_time=(start+time.perf_counter())/2
        self.guard()
        return im

    def gesture(self,x,y,end=None,before_input=None):
        self.guard()
        if self.observe:raise RuntimeError('仅观察模式禁止点击')
        if before_input is not None and not before_input():return False
        self.guard()
        start=x,y
        finish=end if isinstance(end,tuple) else (x,end if end is not None else y)
        dst,dx,dy=_input_target(self.hwnd,self.pid,self.raw_size,start,finish)
        x,y=x-dx,y-dy
        ex,ey=finish[0]-dx,finish[1]-dy
        if self.stop.is_set():return False
        post(dst,512,x,y)
        if self.stop.is_set():return False
        self.guard()
        if _input_target(self.hwnd,self.pid,self.raw_size,start,finish)!=(dst,dx,dy):
            raise RuntimeError('微信点击区域已改变，请重试')
        self.press_time=time.perf_counter()
        post(dst,513,x,y,1)
        last=y
        last_x=x
        try:
            if end is None:
                self.stop.wait(.035)
            else:
                for i in range(1,21):
                    if self.stop.wait(.02):break
                    self.guard()
                    if _input_target(self.hwnd,self.pid,self.raw_size,start,finish)!=(dst,dx,dy):
                        raise RuntimeError('微信点击区域已改变，滑动已停止')
                    step_y=round(y+(ey-y)*i/20)
                    step_x=round(x+(ex-x)*i/20)
                    if dst==self.hwnd and u.ChildWindowFromPointEx(dst,w.POINT(step_x,step_y),5)!=dst:
                        raise RuntimeError('滑动位置被遮挡，已停止')
                    last_x,last=step_x,step_y
                    post(dst,512,last_x,last,1)
        finally:
            pid=w.DWORD()
            u.GetWindowThreadProcessId(dst,c.byref(pid))
            if pid.value==self.pid:post(dst,514,last_x,last)
        return True

    def tap(self,name,before_input=None):
        return self.gesture(*self.point(name),before_input=before_input)

    def swipe_catalog(self,down=True):
        l,t,r,b=self.box()
        start,end=[round(t+(b-t)*v) for v in ((.78,.22) if down else (.22,.78))]
        self.gesture(round(l+.8*(r-l)),start,end)


if sys.platform == 'darwin':
    from macos_backend import WeChatSession, capture, find, identity, size
