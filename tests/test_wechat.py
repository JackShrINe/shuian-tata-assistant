import sys
import threading
import unittest
from unittest.mock import patch
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

@unittest.skipUnless(sys.platform=='win32','Windows only')
class WeChatTests(unittest.TestCase):
    def setUp(self):
        import wechat_backend as backend
        self.backend=backend
        self.session=backend.WeChatSession((1,2,(326,614)),dict(package='WeChatAppEx',
            region=[0,44/614,1,1],points={'forward':[.5,.5]}),threading.Event())

    def test_crop_and_point(self):
        self.assertEqual(self.session.box(),(0,44,326,614))
        self.assertEqual(self.session.point('forward'),(163,329))

    def test_observe_blocks_input(self):
        with patch.object(self.session,'guard'),patch.object(self.backend,'post') as send:
            with self.assertRaises(RuntimeError):self.session.tap('forward')
            with self.assertRaises(RuntimeError):self.session.swipe_catalog()
            send.assert_not_called()

    def test_stop_blocks_input(self):
        self.session.observe=False
        self.session.stop.set()
        with self.assertRaises(RuntimeError):self.session.tap('forward')

    def test_changed_target(self):
        with patch.object(self.backend,'identity',return_value=3):
            with self.assertRaises(RuntimeError):self.session.guard()
        with patch.object(self.backend,'identity',return_value=2),patch.object(self.backend,'size',return_value=(327,614)):
            with self.assertRaises(RuntimeError):self.session.guard()

    def test_fishing_veto(self):
        self.session.observe=False
        with patch.object(self.session,'guard'),patch.object(self.backend,'post') as send:
            self.assertFalse(self.session.tap('forward',before_input=lambda:False))
            send.assert_not_called()

    def test_renderer_rounding_maps_to_child_and_rejects_larger_changes(self):
        self.session.observe=False
        self.session.raw_size=(616,1215)
        def set_pid(window,pid):
            pid._obj.value=2
        def set_origin(window,parent,point,count):
            point._obj.x=-1
        with patch.object(self.session,'guard'),patch.object(self.backend,'u') as api, \
             patch.object(self.backend,'size',return_value=(617,1215)) as size, \
             patch.object(self.backend,'post') as post:
            api.FindWindowExW.side_effect=lambda parent,after,*_: 0 if after else 3
            api.GetWindowThreadProcessId.side_effect=set_pid
            self.assertTrue(self.session.gesture(355,1163))
            post.assert_any_call(3,513,355,1163,1)
            api.MapWindowPoints.side_effect=set_origin
            self.assertTrue(self.session.gesture(355,1163))
            post.assert_any_call(3,513,356,1163,1)
            post.reset_mock()
            size.return_value=(620,1215)
            with self.assertRaisesRegex(RuntimeError,'渲染窗口'):
                self.session.gesture(355,1163)
            post.assert_not_called()

    def test_wechat_toolbar_and_saved_full_window(self):
        from PIL import Image
        for w,h,top in [(356,622,44),(326,570,44),(534,933,66),(712,1244,44),(616,1149,66)]:
            image=Image.new('RGB',(w,h+top),'white')
            image.paste('orange',(0,top,w,h+top))
            profile={'region':[0,0,1,1]}
            self.backend.update_region(profile,image)
            self.assertEqual(profile['region'],[0,top/(h+top),1,1])
            custom={'region':[.05,.08,.95,.98]}
            self.backend.update_region(custom,image)
            self.assertEqual(custom['region'],[.05,.08,.95,.98])
