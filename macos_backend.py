"""WeChat mini-game transport on macOS 14+ (ScreenCaptureKit and Quartz)."""
from contextlib import nullcontext
from dataclasses import dataclass
from functools import lru_cache
import sys
import threading
import time
import re

from PIL import Image

from adb_backend import Session
from visual import BlankFrame

if sys.platform == 'darwin':
    import AppKit
    import Foundation
    import Quartz as Q
    import ScreenCaptureKit as SC
    from objc import autorelease_pool
else:  # Allow testing the transport with fake native APIs on Windows.
    AppKit = Foundation = Q = SC = None
    autorelease_pool = nullcontext


def _permission(input_access=False):
    if input_access:
        check, request = Q.CGPreflightPostEventAccess, Q.CGRequestPostEventAccess
        pane = '辅助功能'
    else:
        check, request = Q.CGPreflightScreenCaptureAccess, Q.CGRequestScreenCaptureAccess
        pane = '屏幕录制（屏幕与系统音频录制）'
    if not check():
        # The binding worker must never block Tk waiting for a system dialog.
        def prompt():
            request()
        Foundation.NSOperationQueue.mainQueue().addOperationWithBlock_(prompt)
        raise RuntimeError(f'请在系统设置 → 隐私与安全性 → {pane} 中允许本助手，退出并重新打开助手。')


def _result(start, timeout=5):
    """Wait for one ScreenCaptureKit callback, including when called from Tk."""
    done = threading.Event()
    result = []

    def complete(value, error):
        result.append((value, error))
        done.set()

    start(complete)
    if threading.current_thread() is threading.main_thread():
        deadline = time.monotonic() + timeout
        while not done.is_set() and time.monotonic() < deadline:
            Q.CFRunLoopRunInMode(Q.kCFRunLoopDefaultMode, .01, False)
    else:
        done.wait(timeout)
    if not done.is_set():
        raise RuntimeError('微信截图超时，请检查屏幕录制权限并重新绑定')
    value, error = result[0]
    if error is not None or value is None:
        reason = error.localizedDescription() if error is not None else '未收到画面'
        raise RuntimeError(f'微信截图失败，请检查屏幕录制权限并重新绑定。{reason}')
    return value


def _wechat_app(app):
    if app is None:
        return False
    bundle = str(app.bundleIdentifier() or '').lower()
    if bundle.startswith(('com.tencent.xinwechat', 'com.tencent.wechat', 'com.tencent.weixin')):
        return True
    # Some mini-game helpers use a separate bundle ID inside the host app.
    exe = app.executableURL()
    return bool(exe and '/wechat.app/contents/' in str(exe.path()).lower())


_GAME_TITLE = re.compile(
    r'(?:(?:微信|wechat|weixin)(?:小游戏|小程序)?[\s·:：|—-]*)?'
    r'塔塔(?:冒险队|冒險隊)(?:[\s·:：|—-]+(?:微信|wechat|weixin)(?:小游戏|小程序)?)?', re.I)


@dataclass(frozen=True)
class _Window:
    number: int
    pid: int
    x: float
    y: float
    width: float
    height: float

    def point(self, pixels, x, y):
        w, h = pixels
        if not (0 <= x < w and 0 <= y < h):
            raise RuntimeError('点击位置超出微信游戏画面，请重新绑定')
        # Both CGWindowBounds and CGEvent use global points, including on
        # monitors left of the primary display. ScreenCaptureKit uses pixels.
        return self.x + x * self.width / w, self.y + y * self.height / h

    def contains(self, x, y):
        return self.x <= x < self.x + self.width and self.y <= y < self.y + self.height


def _window(hwnd=None, foreground=False):
    """Read the live front-to-back list, never reusing positions for input."""
    _permission()
    flags = Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements
    items = Q.CGWindowListCopyWindowInfo(flags, Q.kCGNullWindowID)
    matches, above = [], []
    for item in items or ():
        if item.get('kCGWindowAlpha', 1) <= 0:
            continue
        b = item['kCGWindowBounds']
        window = _Window(int(item['kCGWindowNumber']), int(item['kCGWindowOwnerPID']),
                         b['X'], b['Y'], b['Width'], b['Height'])
        title = str(item.get('kCGWindowName') or '')
        if (item['kCGWindowLayer'] == 0 and (hwnd is None or hwnd == window.number)
                and _GAME_TITLE.fullmatch(title.strip())
                and window.width >= 100 and window.height >= 180):
            app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(window.pid)
            if _wechat_app(app):
                matches.append(window)
                if hwnd is not None:
                    break
        if foreground:
            above.append(window)
    if len(matches) != 1:
        raise RuntimeError('请在 Mac 微信中打开并还原一个「塔塔冒险队」独立小游戏窗口，再重新绑定')
    window = matches[0]
    if foreground:
        front = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        if front is None or (front.processIdentifier() != window.pid and not _wechat_app(front)):
            raise RuntimeError('请将微信游戏切到前台后重新开始')
    return window, above


@lru_cache(maxsize=1)
def _source(hwnd, pid, width, height):
    # SCShareableContent takes much longer than a single frame. Cache only
    # the filter for the bound window, never the desktop image or frame data.
    fetch = SC.SCShareableContent.getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_
    content = _result(lambda cb: fetch(True, True, cb))
    for window in content.windows():
        if window.windowID() != hwnd:
            continue
        owner = window.owningApplication()
        if owner is None or owner.processID() != pid:
            break
        source = SC.SCContentFilter.alloc().initWithDesktopIndependentWindow_(window)
        scale = source.pointPixelScale()
        pixels = round(width * scale), round(height * scale)
        if min(pixels) < 100 or pixels[0] * pixels[1] > 16_000_000:
            raise RuntimeError('微信窗口尺寸异常，请调整窗口并重新绑定')
        return source, pixels
    raise RuntimeError('微信窗口不可截图，请还原游戏窗口并重新绑定')


def _capture_info(window):
    return _source(window.number, window.pid, window.width, window.height)


def find():
    with autorelease_pool():
        window, _ = _window()
        _source.cache_clear()
        return window.number, window.pid, _capture_info(window)[1]


def size(hwnd):
    with autorelease_pool():
        window, _ = _window(hwnd)
        return _capture_info(window)[1]


def identity(hwnd):
    with autorelease_pool():
        return _window(hwnd)[0].pid


def _rgb(image, pixels):
    # Explicit RGBA output handles both BGRA and wide-gamut source formats,
    # without assuming that the window server's rows are tightly packed.
    w, h = pixels
    data = bytearray(w * h * 4)
    context = Q.CGBitmapContextCreate(data, w, h, 8, w * 4,
                                      Q.CGColorSpaceCreateWithName(Q.kCGColorSpaceSRGB),
                                      Q.kCGImageAlphaPremultipliedLast | Q.kCGBitmapByteOrder32Big)
    if context is None:
        raise RuntimeError('无法创建微信截图缓冲区')
    Q.CGContextDrawImage(context, ((0, 0), pixels), image)
    frame = Image.frombytes('RGB', pixels, bytes(data), 'raw', 'RGBX')
    lo, hi = frame.crop((w // 5, h // 5, w * 4 // 5, h * 4 // 5)).convert('L').getextrema()
    if hi - lo < 8:
        raise BlankFrame('游戏区域为空白，请还原微信游戏窗口')
    return frame


def _capture(window):
    source, pixels = _capture_info(window)
    config = SC.SCStreamConfiguration.alloc().init()
    config.setWidth_(pixels[0])
    config.setHeight_(pixels[1])
    config.setShowsCursor_(False)
    config.setIgnoreShadowsSingleWindow_(True)
    config.setScalesToFit_(True)
    image = _result(lambda cb: SC.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(
        source, config, cb))
    return _rgb(image, pixels)


def capture(hwnd):
    with autorelease_pool():
        window, _ = _window(hwnd)
        return _capture(window)


def _send(window, kind, position):
    event = Q.CGEventCreateMouseEvent(None, kind, position, Q.kCGMouseButtonLeft)
    if event is None:
        raise RuntimeError('无法创建鼠标操作，请检查辅助功能权限')
    Q.CGEventSetIntegerValueField(event, Q.kCGMouseEventClickState, 1)
    Q.CGEventSetIntegerValueField(event, Q.kCGMouseEventWindowUnderMousePointer, window.number)
    Q.CGEventSetIntegerValueField(event, Q.kCGMouseEventWindowUnderMousePointerThatCanHandleThisEvent,
                                  window.number)
    # Never post global clicks, even if focus changes between check and post.
    Q.CGEventPostToPid(window.pid, event)


class WeChatSession(Session):
    def __init__(self, target, profile, stop):
        super().__init__(None, profile, stop)
        self.hwnd, self.pid, self.raw_size = target
        self.observe = True

    def _check(self, foreground=False):
        if self.stop.is_set():
            raise RuntimeError('已停止')
        window, above = _window(self.hwnd, foreground)
        if window.pid != self.pid or _capture_info(window)[1] != self.raw_size:
            raise RuntimeError('微信窗口或尺寸已改变，请重新绑定并校准')
        return window, above

    def guard(self, force=False):
        with autorelease_pool():
            self._check()

    def raw_capture(self):
        with autorelease_pool():
            window, _ = self._check()
            start = time.perf_counter()
            image = _capture(window)
            self.frame_uncertainty = (time.perf_counter() - start) / 2
            self.frame_time = start + self.frame_uncertainty
            self._check()
            return image

    def _input_window(self, points):
        window, above = self._check(True)
        for point in points:
            position = window.point(self.raw_size, *point)
            if any(other.contains(*position) for other in above):
                raise RuntimeError('微信游戏被遮挡，请将游戏窗口置于最前方再开始')
        return window

    def gesture(self, x, y, end=None, before_input=None):
        if self.observe:
            raise RuntimeError('仅观察模式禁止点击')
        with autorelease_pool():
            self._check()
            _permission(input_access=True)
            if before_input is not None and not before_input():
                return False
            path = [(x, y)]
            if end is not None:
                ex, ey = end if isinstance(end, tuple) else (x, end)
                path.extend((x + (ex - x) * i / 20, y + (ey - y) * i / 20) for i in range(1, 21))
            window = self._input_window(path)
            last = window.point(self.raw_size, x, y)
            if self.stop.is_set():
                return False
            self.press_time = time.perf_counter()
            _send(window, Q.kCGEventLeftMouseDown, last)
            try:
                if end is None:
                    self.stop.wait(.035)
                for point in path[1:]:
                    if self.stop.wait(.02):
                        break
                    if self._input_window([point]) != window:
                        raise RuntimeError('拖动时微信窗口位置发生变化，请重新开始')
                    last = window.point(self.raw_size, *point)
                    _send(window, Q.kCGEventLeftMouseDragged, last)
            finally:
                _send(window, Q.kCGEventLeftMouseUp, last)
            return True

    def tap(self, name, before_input=None):
        return self.gesture(*self.point(name), before_input=before_input)

    def swipe_catalog(self, down=True):
        l, t, r, b = self.box()
        start, end = [round(t + (b - t) * v) for v in ((.78, .22) if down else (.22, .78))]
        self.gesture(round(l + .8 * (r - l)), start, end)
