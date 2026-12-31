import unittest
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock,patch

import cv2
import numpy as np
from PIL import Image

import engine
import wechat_hunt as hunt
import wechat_lineups as lineup
from local_ocr import OfflineOcr


class OfflineOcrTests(unittest.TestCase):
    def test_first_narrow_crop_then_wide_label(self):
        # A native failure should fail this test, not terminate the test runner.
        code = """
import cv2
from local_ocr import read_text
from wechat_hunt import template
badge=template('wx200')
for width in (80,72,64,128,256,960):
    read_text(cv2.resize(badge,(width,48)))
assert '200' in read_text(badge)
"""
        subprocess.run([sys.executable,'-c',code],cwd=Path(__file__).resolve().parents[1],
                       check=True,timeout=30)

    def test_all_multipliers_no_external_process(self):
        with patch('subprocess.Popen',side_effect=AssertionError('external OCR')):
            ocr=OfflineOcr()
            for value in (1,2,5,10,20,50,100,200):
                with self.subTest(value=value):
                    crop=hunt.template(f'lobby_badge_{value}')
                    self.assertEqual(ocr.read([('zh-Hans-CN',crop)]),[f'{value}倍场'])
            self.assertEqual(ocr.read([('en-US',np.zeros((36,96),np.uint8))]),[''])

    def test_locate_chinese(self):
        im=hunt.template('wx200')
        with patch('subprocess.Popen',side_effect=AssertionError('external OCR')):
            result=engine.ocr(Image.fromarray(im[:,:,::-1]))
        self.assertEqual(result[0]['text'],'200倍场')
        self.assertTrue(0<result[0]['w']<=im.shape[1])

    def test_stage_from_native_pixels(self):
        raw=np.zeros((748,428,3),np.uint8)
        raw[:46,140:240]=cv2.imdecode(np.frombuffer(Path(__file__).with_name('stage_428.png').read_bytes(),np.uint8),1)
        d=lineup.Detector(OfflineOcr())
        for width in (285,330,356,428,534,712):
            with self.subTest(width=width):
                image=cv2.resize(raw,(width,round(width*622/356)),interpolation=cv2.INTER_CUBIC)
                self.assertEqual(lineup.badge(image,d,lineup.canonical(image))[0],(37,25))

    @unittest.skipUnless(Path(__file__).with_name('hunt_bug_330.png').exists() and
                         Path(__file__).with_name('hunt_stock_330.png').exists(),'需要本机围猎画面')
    def test_hunt_lobby_to_arena(self):
        lobby,arena=[cv2.imdecode(np.frombuffer(Path(__file__).with_name(f'hunt_{name}_330.png').read_bytes(),np.uint8),1)
                     for name in ('bug','stock')]
        self.assertTrue(hunt.lobby_200(OfflineOcr(),lobby))
        self.assertTrue(hunt.read_coins_mode(OfflineOcr(),arena))
        session=Mock(observe=True)
        stop=Mock()
        stop.wait.side_effect=[False,False,True]
        log=Mock()
        with patch.object(hunt,'frame',side_effect=[lobby,arena]),patch('subprocess.Popen',side_effect=AssertionError('external OCR')):
            hunt.run(session,stop,log,True,True,15,False,False)
        session.gesture.assert_not_called()
        self.assertIn('已识别围猎大厅',str(log.call_args_list))
        self.assertIn('等待萨满',str(log.call_args_list))
