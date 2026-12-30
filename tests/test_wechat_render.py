"""Input routing tests for visible and hidden WeChat renderer layouts."""
import sys
import threading
import unittest
from unittest.mock import patch, call

from PIL import Image
import wechat_backend as backend


@unittest.skipUnless(sys.platform=='win32','Windows only')
class RendererTests(unittest.TestCase):
    def setUp(self):
        self.session=backend.WeChatSession((100,20,(625,1179)),{'package':'WeChatAppEx'},threading.Event())
        self.session.observe=False
        self.addCleanup(patch.stopall)
        patch.object(self.session,'guard').start()
        patch.object(self.session.stop,'wait',return_value=False).start()
        self.post=patch.object(backend,'post').start()
        self.size=patch.object(backend,'size',return_value=(626,1179)).start()
        self.api=patch.object(backend,'u').start()
        self.api.IsWindowVisible.return_value=False
        self.api.IsWindowEnabled.return_value=True
        self.api.ChildWindowFromPointEx.return_value=100
        self.children={0:101,101:0}
        self.api.FindWindowExW.side_effect=lambda h,after,*a:self.children[after]
        self.api.GetWindowThreadProcessId.side_effect=lambda h,p:setattr(p._obj,'value',20)

    def test_hidden_host_uses_same_process_root_once(self):
        self.assertTrue(self.session.gesture(311,1046))
        self.assertEqual(self.post.call_args_list,[call(100,512,311,1046),
                                                   call(100,513,311,1046,1),
                                                   call(100,514,311,1046)])
        for args in self.api.ChildWindowFromPointEx.call_args_list:
            self.assertEqual(args.args[2],5)

    def test_later_visible_renderer_has_priority(self):
        self.children={0:101,101:102,102:0}
        self.api.IsWindowVisible.side_effect=lambda h:h==102
        self.assertTrue(self.session.gesture(300,205))
        self.post.assert_any_call(102,513,300,205,1)
        self.api.ChildWindowFromPointEx.assert_not_called()

    def test_no_foreign_or_ambiguous_or_missing_receiver(self):
        self.api.IsWindowVisible.return_value=True
        for self.children in ({0:0},{0:101,101:102,102:0}):
            with self.assertRaises(RuntimeError):self.session.gesture(39,112)
        self.children={0:101,101:0}
        self.api.GetWindowThreadProcessId.side_effect=lambda h,p:setattr(p._obj,'value',1234)
        with self.assertRaises(RuntimeError):self.session.gesture(39,112)
        self.post.assert_not_called()

    def test_hidden_host_not_in_bounds(self):
        self.size.return_value=(625,1240)
        with self.assertRaises(RuntimeError):self.session.gesture(60,200)
        self.post.assert_not_called()

    def test_disabled_game_or_covered_destination(self):
        self.api.IsWindowEnabled.return_value=False
        with self.assertRaises(RuntimeError):self.session.gesture(120,221)
        self.api.IsWindowEnabled.return_value=True
        self.api.ChildWindowFromPointEx.side_effect=lambda h,p,flags:100 if p.x<400 else 777
        with self.assertRaises(RuntimeError):self.session.gesture(120,221,(418,221))
        self.post.assert_not_called()

    def test_render_switch_mid_drag_releases_original_receiver(self):
        self.api.IsWindowVisible.side_effect=[False,False,False,True]
        with self.assertRaises(RuntimeError):self.session.gesture(120,221,(420,221))
        self.assertEqual(self.post.call_args_list[-1],call(100,514,135,221))
        self.assertEqual(sum(e.args[1]==513 for e in self.post.call_args_list),1)

    def test_receiver_changes_before_press(self):
        self.api.IsWindowVisible.side_effect=[False,True]
        with self.assertRaises(RuntimeError):self.session.gesture(150,285)
        self.post.assert_called_once_with(100,512,150,285)

    def test_hidden_drag_does_not_send_to_overlay(self):
        self.api.ChildWindowFromPointEx.side_effect=lambda h,p,flags:777 if 190<=p.x<=220 else 100
        with self.assertRaises(RuntimeError):self.session.gesture(120,221,(420,221))
        self.assertEqual(self.post.call_args_list[-1],call(100,514,180,221))
        self.assertTrue(all(e.args[0]==100 for e in self.post.call_args_list))


class ToolbarTests(unittest.TestCase):
    def test_bright_header_with_stronger_edges_in_game(self):
        im=Image.new('RGB',(542,1023),'white')
        im.paste((205,245,255),(0,44,542,1023))
        im.paste((0,0,0),(100,80,442,86))
        self.assertEqual(backend.auto_region(im),[0,44/1023,1,1])

    def test_dark_footer_of_toolbar_wins_over_later_colour_change(self):
        im=Image.new('RGB',(616,1215),'white')
        im.paste((32,32,32),(0,66,616,94))
        im.paste((148,205,213),(0,94,616,1215))
        self.assertEqual(backend.auto_region(im),[0,66/1215,1,1])

    def test_failed_calibration_never_reuses_old_automatic_region(self):
        profile={'region_auto':True,'region':[0,.05,1,1]}
        backend.update_region(profile,Image.new('RGB',(1024,750),'black'))
        self.assertNotIn('region',profile)
