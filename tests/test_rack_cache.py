from unittest import TestCase
from unittest.mock import Mock, patch
import numpy as np
import wechat_lineups as w


class RackTests(TestCase):
    def setUp(self):
        self.frames=[np.random.default_rng(i).integers(0,256,(622,356,3),dtype=np.uint8) for i in range(7)]
        self.page=0
        self.locations={'frugling':1,'taptail':6}
        self.auto=Mock(stage=(37,11),tried={},rack=w.RackCache(),sprites={f:f for f in self.locations})
        self.auto.read.side_effect=lambda:(self.frames[self.page],None)
        self.swipe=Mock(side_effect=self.slide)

    def slide(self,auto,left):
        dest=self.page+(-1 if left else 1)
        if not 0<=dest<len(self.frames):return True
        self.page=dest
        return False

    def cards(self,auto,im,wanted):
        return {f:(216,416) for f,i in self.locations.items() if self.page==i and f in wanted}

    def scan(self,auto,im,wanted):
        return {f'a{self.page}':(35,416),f'b{self.page}':(93,480),**self.cards(auto,im,wanted)}

    def test_once_refresh_cancel(self):
        self.page=3
        with patch.object(w,'slide356',self.swipe),patch.object(w,'cards356',self.scan):
            self.assertTrue(w.Auto.prepare(self.auto))
            self.swipe.reset_mock()
            self.assertFalse(w.Auto.prepare(self.auto))
            self.swipe.assert_not_called()
            self.locations['frugling']=4
            w.scan_rack(self.auto)
            self.assertEqual(self.auto.rack.locations['frugling'],[4])
            old=self.auto.rack.pages
            self.auto.check.side_effect=RuntimeError('stop')
            with self.assertRaisesRegex(RuntimeError,'stop'):w.scan_rack(self.auto)
            self.assertIs(old,self.auto.rack.pages)
            self.auto.move.assert_not_called()

    def test_unknown(self):
        self.auto.rack.add(self.frames[0],self.scan(None,None,self.locations))
        self.assertIsNone(self.auto.rack.position(self.frames[1]))
        self.assertIsNone(self.auto.rack.direction(self.frames[0],['unknown']))

    @patch.object(w,'supplemental',lambda:{})
    def test_cached_replacement_after_reorder(self):
        for self.page,im in enumerate(self.frames):
            self.auto.rack.add(im,self.scan(None,None,self.locations))
        self.page=0
        self.locations['frugling']=2
        source=w.guides((37,10))[0].key
        with patch.object(w,'identify356',side_effect=lambda _:list(source)), \
             patch.object(w,'slide356',self.swipe),patch.object(w,'cards356',self.cards), \
             patch.object(w,'move_checked'),patch.object(w,'replace356') as place, \
             patch.object(w,'record356') as save:
            w.run356(self.auto)
            self.assertEqual(self.swipe.call_count,6)
            self.assertEqual([c.args[2] for c in place.call_args_list],['frugling','taptail'])
            self.assertEqual(self.auto.rack.locations['frugling'],[2])
            self.assertEqual(tuple(save.call_args.args[1]),w.guides((37,11))[0].key)

    def test_observe(self):
        with self.assertRaisesRegex(RuntimeError,'仅观察'):
            w.manual_scan(Mock(observe=True),None,None,self.auto.rack)

    def test_recheck_battle_button_after_scan(self):
        from PIL import Image
        import wechat_tasks as tasks
        stop=Mock()
        stop.is_set.side_effect=[False]*8+[True,True]
        session=Mock(observe=False)
        session.raw_capture.return_value=Image.new('RGB',(326,614))
        session.box.return_value=(0,44,326,614)
        self.auto.prepare.side_effect=[True,False]
        labels=[('当前阵容出战',(x,.9)) for x in (.8,.8,.7,.7)]
        with patch.object(tasks,'mainline',side_effect=labels):
            tasks._loop(session,stop,Mock(),'main',float('inf'),self.auto)
        session.gesture.assert_called_once_with(228,557,None)
        self.auto.apply.assert_not_called()
