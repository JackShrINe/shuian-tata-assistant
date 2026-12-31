from pathlib import Path
import unittest
from unittest.mock import Mock,patch,call
import numpy as np
from PIL import Image
import cv2
import wechat_hunt as wx

def scene(**kw):
    args=dict(arena=True,exit=True,lock=True,rage=True,bosses=(0,),score=np.zeros((16,80),bool),
              lock_point=(320,522),rage_point=(320,455),exit_point=(178,599))
    args.update(kw)
    return wx.Scene(**args)

class HuntWeChat(unittest.TestCase):
    def begin(self):
        r=wx.Round(True,8)
        self.assertIsNone(r.step(scene(),0))
        self.assertEqual(r.step(scene(),.2),'lock')
        return r

    def test_no_blind_rage(self):
        r=self.begin()
        self.assertIsNone(r.step(scene(),.3))
        self.assertIsNone(r.step(scene(bosses=(),active=True),.4))
        self.assertEqual(r.step(scene(bosses=()),2.3),'lost')

    def test_both_once(self):
        r=self.begin()
        self.assertEqual(r.step(scene(active=True),.4),'rage')
        self.assertIsNone(r.step(scene(active=True),.6))
        self.assertEqual(r.step(scene(kill=True),.8),'death')

    def test_score(self):
        r=self.begin()
        change=scene(score=np.ones((16,80),bool))
        self.assertIsNone(r.step(change,.5))
        self.assertEqual(r.step(change,.7),'score')

    def test_timeout(self):
        self.assertEqual(self.begin().step(scene(),9),'timeout')

    def test_marker_transfer(self):
        r=self.begin()
        r.step(scene(marker=(.1,.1)),.4)
        switched=scene(bosses=(),marker=(.8,.8))
        self.assertIsNone(r.step(switched,.6))
        self.assertEqual(r.step(switched,.8),'transfer')

    def test_no_stock(self):
        with self.assertRaisesRegex(RuntimeError,'狂暴库存'):
            self.drive(False,stocks=[5,0])
        with self.assertRaisesRegex(RuntimeError,'锁定库存'):
            self.drive(False,stocks=[0])

    def test_auto_next_waits_for_replenishment_without_pressing_empty_skill(self):
        session=Mock(observe=False)
        session.box.return_value=(0,44,356,666)
        stop=Mock()
        stop.wait.side_effect=[False]*7+[True]
        with patch.object(wx,'frame',return_value=np.zeros((622,356,3),np.uint8)), \
             patch.object(wx,'inspect',return_value=scene()), \
             patch.object(wx,'read_coins_mode',return_value=True), \
             patch.object(wx,'quantity',side_effect=[0,None,5,9]):
            wx.run(session,stop,Mock(),False,True,15,True,False)
        self.assertEqual(stop.wait.call_args_list.count(call(2)),2)
        session.gesture.assert_called_once_with(320,566)

    def test_unreadable_stock(self):
        self.assertEqual(self.drive(False,stocks=[None,None]),[call(320,566),call(320,499),call(178,643)])

    def test_multiplier(self):
        with self.assertRaisesRegex(RuntimeError,'200 倍场'):
            self.drive(False,correct=False)

    def drive(self,observe,stocks=None,correct=True):
        session=Mock(observe=observe)
        session.box.return_value=(0,44,356,666)
        stop=Mock()
        frames=[scene(),scene(),scene(),scene(active=True),scene(active=True),scene(kill=True),wx.Scene(start=(178,570))]
        stop.wait.side_effect=[False]*len(frames)+[True]
        with patch.object(wx,'OfflineOcr'),patch.object(wx,'frame',return_value=np.zeros((622,356,3),np.uint8)),patch.object(wx,'inspect',side_effect=frames),patch.object(wx,'quantity',side_effect=stocks or [5,9]),patch.object(wx,'read_coins_mode',return_value=correct):
            try:wx.run(session,stop,Mock(),observe,True,8,False,False,True)
            except Exception:
                session.gesture.assert_not_called()
                raise
        return session.gesture.call_args_list

    def test_full_cycle(self):
        self.assertEqual(self.drive(False),[call(320,566),call(320,499),call(178,643)])

    def test_room_returns_to_lobby_with_blank_frame_then_reenters(self):
        session=Mock(observe=False)
        session.box.return_value=(0,66,616,1215)
        stop=Mock()
        im=np.zeros((664,356,3),np.uint8)
        lobby=wx.Scene(start=(205,634))
        frames=[scene(),scene(),scene(),scene(active=True),lobby,lobby,lobby,scene()]
        captures=[im]*5+[wx.BlankFrame('transition')]+[im]*3
        stop.wait.side_effect=[False]*len(captures)+[True]
        with patch.object(wx,'frame',side_effect=captures),patch.object(wx,'inspect',side_effect=frames), \
             patch.object(wx,'read_coins_mode',return_value=True),patch.object(wx,'quantity',return_value=5), \
             patch.object(wx.time,'monotonic',side_effect=range(len(captures))), \
             patch.object(wx,'lobby_200',return_value=True):
            wx.run(session,stop,Mock(),False,True,15,True,False)
        self.assertEqual(session.gesture.call_count,3)
        session.gesture.assert_called_with(355,1163)

    def test_entry_rechecks_multiplier_and_retries_only_in_stable_lobby(self):
        session=Mock(observe=False)
        session.box.return_value=(0,66,616,1215)
        stop=Mock()
        times=[0,.2,.7,1,2,3.4,3.6,4.5,6.1,6.3,9.2]
        stop.wait.side_effect=[False]*len(times)+[True]
        with patch.object(wx,'frame',return_value=np.zeros((664,356,3),np.uint8)), \
             patch.object(wx,'inspect',return_value=wx.Scene(start=(205,634))), \
             patch.object(wx.time,'monotonic',side_effect=times), \
             patch.object(wx,'lobby_200',return_value=True) as check:
            with self.assertRaisesRegex(RuntimeError,'三次'):
                wx.run(session,stop,Mock(),False,True,15,True,False)
        self.assertEqual(check.call_count,3)
        self.assertEqual(session.gesture.call_count,3)

    def test_observe(self):
        self.assertEqual(self.drive(True),[])

    def test_other_player_popup(self):
        im=np.zeros((622,356,3),np.uint8)
        for name,x,y in [('exit',166,586),('badge',177,6)]:
            t=wx.template(name);h,w=t.shape[:2]
            im[y:y+h,x:x+w]=t
        t=cv2.resize(wx.template('arena-shaman_score_other'),None,fx=.33,fy=.33,interpolation=cv2.INTER_AREA)
        h,w=t.shape[:2];im[203:203+h,40:40+w]=t
        self.assertTrue(wx.inspect(im,Mock(),True).kill)

    def test_entry_portrait_disappears_before_reticle_visible(self):
        r=self.begin()
        self.assertEqual(r.step(scene(active=True),1),'rage')
        hidden=scene(bosses=(),active=True)
        self.assertIsNone(r.step(hidden,4.1))
        self.assertIsNone(r.step(scene(bosses=(),marker=(.86,.21)),5.1))
        self.assertIsNone(r.step(scene(bosses=(),marker=(.84,.23)),6.3))
        self.assertIsNone(r.step(hidden,7.05))
        self.assertEqual(r.step(scene(bosses=(),kill=True),7.1),'death')
        self.assertEqual(r.step(hidden,7.3),'lost')

    def test_native_lobby_requires_multiplier(self):
        im=np.zeros((622,356,3),np.uint8)
        im[581:604,166:242]=wx.template('wxstart')
        self.assertIsNone(wx.inspect(im,Mock()).start)
        im[360:378,213:269]=wx.template('wx200')
        self.assertEqual(wx.inspect(im,Mock()).start,(204,592))

    def test_tall_wechat_client_keeps_toolbar_out_and_maps_bottom_buttons(self):
        session=Mock()
        session.box.return_value=(0,66,616,1215)
        session.raw_capture.return_value=Image.new('RGB',(616,1215))
        im=wx.frame(session)
        self.assertEqual(im.shape,(664,356,3))
        def place(name,x,y):
            t=wx.template(name)
            h,w=t.shape[:2]
            im[y-h//2:y-h//2+h,x-w//2:x-w//2+w]=t
        place('wx200',243,407)
        place('wxstart',205,634)
        start=wx.inspect(im,Mock()).start
        self.assertEqual(start,(205,634))
        self.assertTrue(wx.lobby_200(wx.OfflineOcr(),im))
        wx.tap(session,start,len(im))
        session.gesture.assert_called_once_with(355,1163)
        im.fill(0)
        place('badge',210,17)
        place('lock',316,562)
        place('rage',316,493)
        place('exit',178,640)
        o=wx.inspect(im,Mock())
        self.assertTrue(o.arena and o.lock and o.rage and o.exit)
        self.assertEqual((o.lock_point,o.rage_point,o.exit_point),((316,562),(316,493),(178,640)))
        wx.tap(session,o.lock_point,len(im))
        session.gesture.assert_called_with(547,1038)

    def test_marker_requires_border(self):
        im=np.zeros((622,356,3),np.uint8)
        for color,thickness in [((13,46,166),7),((216,242,247),3)]:
            cv2.circle(im,(299,146),13,color,thickness)
            cv2.line(im,(280,146),(289,146),color,thickness)
            cv2.line(im,(309,146),(318,146),color,thickness)
            cv2.line(im,(299,127),(299,136),color,thickness)
            cv2.line(im,(299,156),(299,165),color,thickness)
        self.assertEqual(wx.marker(im),(299/356,146/622))
        im[im[:,:,2]==166]=0
        self.assertIsNone(wx.marker(im))

    @unittest.skipUnless(Path(__file__).with_name('hunt_bug_330.png').is_file() and Path(__file__).with_name('hunt_stock_330.png').is_file(),'需要本机游戏截图')
    def test_small_wechat_window(self):
        from pathlib import Path
        def fixture(name):
            path=Path(__file__).with_name('hunt_'+name+'_330.png')
            return cv2.imdecode(np.frombuffer(path.read_bytes(),np.uint8),1)
        self.assertIsNotNone(wx.inspect(fixture('bug'),Mock()).start)
        ocr=wx.OfflineOcr()
        self.addCleanup(ocr.close)
        for width in (330,356,392,420,500):
            with self.subTest(width=width):
                im=cv2.resize(fixture('stock'),(width,round(width*622/356)),interpolation=cv2.INTER_AREA)
                im=cv2.resize(im,(356,622),interpolation=cv2.INTER_CUBIC)
                o=wx.inspect(im,Mock())
                self.assertTrue(o.arena and o.lock and o.rage)
                self.assertEqual(wx.quantity(ocr,im,533),18)
                self.assertEqual(wx.quantity(ocr,im,465),22)

    def test_ambiguous_inventory(self):
        ocr=Mock()
        ocr.read.return_value=['22 22 22','72 72 72','22 22 22']
        self.assertIsNone(wx.quantity(ocr,np.zeros((622,356,3),np.uint8),533))

    def test_lobby_observer_does_not_timeout(self):
        stop=Mock()
        stop.wait.side_effect=[False,False,False,True]
        session=Mock(observe=True)
        emit=Mock()
        with patch.object(wx,'OfflineOcr'),patch.object(wx,'frame'),patch.object(wx,'inspect',return_value=wx.Scene(start=(204,593))),patch.object(wx.time,'monotonic',side_effect=[0,7,14]):
            wx.run(session,stop,emit,True,True,15,False,False,True)
        session.gesture.assert_not_called()
        self.assertIn('已识别围猎大厅',str(emit.call_args_list))

    def test_lobby_mixed_multiplier(self):
        ocr=Mock()
        ocr.read.return_value=['200 倍','100 倍','200 倍','']
        self.assertFalse(wx.lobby_200(ocr,np.zeros((622,356,3),np.uint8)))
