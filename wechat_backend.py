"""Windows WeChat mini-game client capture and window-local input."""
import ctypes as c
from ctypes import wintypes as w
from pathlib import Path
import time
from PIL import Image
from adb_backend import Session

u,g,k=c.windll.user32,c.windll.gdi32,c.windll.kernel32
for f in (u.GetDC,g.CreateCompatibleDC,g.CreateCompatibleBitmap,g.SelectObject,k.OpenProcess):
    f.restype=w.HANDLE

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
            raise RuntimeError('游戏区域为空白，请还原微信游戏窗口')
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

def auto_region(image):
    """Find the WeChat chrome boundary independently of Windows DPI."""
    import numpy as np
    width,height=image.size
    band=np.asarray(image.convert('L'))[:min(height,180)]
    # Look for a nearly uniform toolbar (light or dark) above a distinct edge.
    edge=np.mean(np.abs(np.diff(band.astype(float),axis=0)),axis=1)
    candidates=[]
    for y in range(18,min(len(band)-3,height-179)):
        if abs((height-y)/width-622/356)>.045 or edge[y-1]<12:continue
        top=band[:y]
        if np.mean(abs(top.astype(float)-float(np.median(top)))<22)>.70:
            candidates.append((edge[y-1],y))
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
            if rect and rect!=[0,0,1,1]:return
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
        dst=u.FindWindowExW(self.hwnd,0,'Chrome_RenderWidgetHostHWND',None)
        pid=w.DWORD()
        u.GetWindowThreadProcessId(dst,c.byref(pid))
        origin=w.POINT()
        u.MapWindowPoints(dst,self.hwnd,c.byref(origin),1)
        if not dst or pid.value!=self.pid or size(dst)!=self.raw_size or origin.x or origin.y:
            raise RuntimeError('微信渲染窗口已改变，请重新绑定')
        post(dst,512,x,y)
        post(dst,513,x,y,1)
        last=y
        last_x=x
        ex,ey=end if isinstance(end,tuple) else (x,end)
        try:
            if end is None:
                self.stop.wait(.035)
            else:
                for i in range(1,21):
                    if self.stop.wait(.02):break
                    self.guard()
                    last=round(y+(ey-y)*i/20)
                    last_x=round(x+(ex-x)*i/20)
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
