"""Offline tests for macOS capture and input. No screen or mouse access."""
import threading
import unittest
from unittest.mock import Mock, patch

import macos_backend as mac
from visual import BlankFrame


def row(number=37, pid=42, title='塔塔冒险队', x=-500):
    return dict(kCGWindowName=title, kCGWindowNumber=number, kCGWindowOwnerPID=pid,
                kCGWindowLayer=0, kCGWindowAlpha=1,
                kCGWindowBounds=dict(X=x, Y=20, Width=400, Height=720))


def app(pid, bundle='com.tencent.xinWeChat'):
    result = Mock()
    result.bundleIdentifier.return_value = bundle
    result.executableURL.return_value = None
    result.processIdentifier.return_value = pid
    return result


class MacBackendTests(unittest.TestCase):
    def setUp(self):
        self.q = Mock(kCGWindowListOptionOnScreenOnly=1, kCGWindowListExcludeDesktopElements=16,
                      kCGEventLeftMouseDown=1, kCGEventLeftMouseUp=2, kCGEventLeftMouseDragged=6,
                      kCGImageAlphaPremultipliedLast=1, kCGBitmapByteOrder32Big=16384)
        self.sc, self.kit, self.foundation = Mock(), Mock(), Mock()
        self.q.CGWindowListCopyWindowInfo.return_value = [row()]
        self.kit.NSRunningApplication.runningApplicationWithProcessIdentifier_.return_value = app(42)
        self.front = self.kit.NSWorkspace.sharedWorkspace.return_value.frontmostApplication
        self.front.return_value = app(42)
        item = Mock()
        item.windowID.return_value = 37
        item.owningApplication.return_value.processID.return_value = 42
        content = Mock()
        content.windows.return_value = [item]
        self.fetch = self.sc.SCShareableContent.getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_
        self.fetch.side_effect = lambda d, s, cb: cb(content, None)
        source = self.sc.SCContentFilter.alloc.return_value.initWithDesktopIndependentWindow_.return_value
        source.pointPixelScale.return_value = 2
        shot = self.sc.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_
        shot.side_effect = lambda src, cfg, cb: cb(object(), None)
        self.q.CGBitmapContextCreate.side_effect = lambda data, *args: data
        self.q.CGEventCreateMouseEvent.side_effect = lambda _, kind, pos, button: (kind, pos)
        self.stop = threading.Event()
        self.stop.wait = Mock(return_value=False)
        self.session = mac.WeChatSession((37, 42, (800, 1440)), dict(package='WeChatAppEx'), self.stop)
        self.session.observe = False
        native = patch.multiple(mac, Q=self.q, SC=self.sc, AppKit=self.kit, Foundation=self.foundation)
        native.start()
        self.addCleanup(native.stop)
        mac._source.cache_clear()
        self.addCleanup(mac._source.cache_clear)

    def test_bind_and_capture_retina_single_window_even_when_background(self):
        self.front.return_value = app(21, 'com.example.editor')
        self.assertEqual(mac.find(), (37, 42, (800, 1440)))
        self.assertEqual(mac.identity(37), 42)
        self.assertEqual(mac.size(37), (800, 1440))
        with self.assertRaises(BlankFrame):
            mac.capture(37)

        def draw(data, rect, image):
            middle = (720 * 800 + 400) * 4
            data[middle:middle+4] = bytes([255, 96, 12, 255])

        self.q.CGContextDrawImage.side_effect = draw
        image = self.session.raw_capture()
        self.assertEqual(image.size, (800, 1440))
        self.assertEqual(image.getpixel((400, 720)), (255, 96, 12))
        self.assertGreater(self.session.frame_time, 0)
        self.fetch.assert_called_once()
        config = self.sc.SCStreamConfiguration.alloc.return_value.init.return_value
        config.setIgnoreShadowsSingleWindow_.assert_called_with(True)
        config.setShowsCursor_(False)
        config.setWidth_.assert_called_with(800)
        config.setHeight_.assert_called_with(1440)
        self.q.CGEventPostToPid.assert_not_called()

    def test_title_and_owner(self):
        self.q.CGWindowListCopyWindowInfo.return_value = [row(title='塔塔冒險隊 - WeChat')]
        self.assertEqual(mac.identity(37), 42)
        self.kit.NSRunningApplication.runningApplicationWithProcessIdentifier_.return_value = app(42, 'browser')
        with self.assertRaises(RuntimeError):
            mac.find()

    def test_no_binding_to_ambiguous_or_missing_window(self):
        for items in ([], [row(), row(number=12)], [row(title='塔塔冒险队攻略')]):
            self.q.CGWindowListCopyWindowInfo.return_value = items
            with self.assertRaises(RuntimeError):
                mac.find()

    def test_permission_failures_never_click(self):
        self.q.CGPreflightScreenCaptureAccess.return_value = False
        with self.assertRaisesRegex(RuntimeError, '屏幕录制'):
            mac.find()
        self.q.CGPreflightScreenCaptureAccess.return_value = True
        self.q.CGPreflightPostEventAccess.return_value = False
        with self.assertRaisesRegex(RuntimeError, '辅助功能'):
            self.session.tap('fight')
        self.q.CGEventPostToPid.assert_not_called()

    def test_negative_origin_and_retina_click(self):
        self.assertTrue(self.session.gesture(400, 720))
        calls = self.q.CGEventPostToPid.call_args_list
        self.assertEqual([c.args for c in calls], [(42, (1, (-300., 380.))), (42, (2, (-300., 380.)))])

    def test_stop_cancel_observe_and_bounds(self):
        self.assertFalse(self.session.tap('fish_action', before_input=lambda: False))
        with self.assertRaisesRegex(RuntimeError, '超出'):
            self.session.gesture(120, 250, (800, 300))
        self.session.observe = True
        with self.assertRaisesRegex(RuntimeError, '仅观察'):
            self.session.gesture(120, 250)
        self.session.observe = False
        self.stop.set()
        with self.assertRaisesRegex(RuntimeError, '已停止'):
            self.session.gesture(120, 250)
        self.q.CGEventPostToPid.assert_not_called()

    def test_focus_overlay_and_window_identity(self):
        self.front.return_value = app(15, 'com.example.editor')
        with self.assertRaisesRegex(RuntimeError, '前台'):
            self.session.tap('fight')
        self.front.return_value = app(42)
        self.q.CGWindowListCopyWindowInfo.return_value = [row(number=20, title='遮挡'), row()]
        with self.assertRaisesRegex(RuntimeError, '遮挡'):
            self.session.tap('fight')
        self.q.CGWindowListCopyWindowInfo.return_value = [row(pid=81)]
        with self.assertRaisesRegex(RuntimeError, '重新绑定'):
            self.session.tap('fight')
        self.q.CGEventPostToPid.assert_not_called()

    def test_drag_interrupt_releases_mouse_to_original_pid(self):
        self.front.side_effect = [app(42), app(42), app(15, 'com.example.editor')]
        with self.assertRaisesRegex(RuntimeError, '前台'):
            self.session.gesture(80, 60, (160, 100))
        calls = [c.args for c in self.q.CGEventPostToPid.call_args_list]
        self.assertEqual([c[0] for c in calls], [42, 42, 42])
        self.assertEqual([c[1][0] for c in calls], [1, 6, 2])
        self.assertEqual(calls[-1][1][1], calls[-2][1][1])

    def test_catalog_swipe(self):
        self.session.swipe_catalog()
        calls = [c.args for c in self.q.CGEventPostToPid.call_args_list]
        self.assertEqual(len(calls), 22)
        self.assertGreater(calls[0][1][1][1], calls[-1][1][1][1])

    def test_screenshot_callback_timeout_error_and_main_loop(self):
        with self.assertRaisesRegex(RuntimeError, '超时'):
            mac._result(lambda cb: None, timeout=0)
        error = Mock()
        error.localizedDescription.return_value = '拒绝访问'
        with self.assertRaisesRegex(RuntimeError, '拒绝访问'):
            mac._result(lambda cb: cb(None, error))
        callbacks = []
        self.q.CFRunLoopRunInMode.side_effect = lambda *args: callbacks.pop()('frame', None)
        self.assertEqual(mac._result(callbacks.append), 'frame')


if __name__ == '__main__':
    unittest.main()
