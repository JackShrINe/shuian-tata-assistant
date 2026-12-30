from pathlib import Path
import unittest
from unittest.mock import Mock,patch
from PIL import Image
import wechat_tasks as tasks
import numpy as np

class Tasks(unittest.TestCase):
    def setUp(self):
        self.session=Mock(observe=False)
        self.session.raw_capture.return_value=Image.new('RGB',(326,614))
        self.session.box.return_value=(0,44,326,614)
        self.stop=Mock()
        self.emit=Mock()

    def replay(self,*results):
        self.stop.is_set.side_effect=[False]*(len(results)*2)+[True,True]
        with patch.object(tasks,'mainline',side_effect=results):
            tasks.run(self.session,self.stop,self.emit,'main',1)

    def test_stable(self):
        self.replay(*[('进入关卡',(.5,.5))]*5)
        self.session.gesture.assert_called_once_with(163,329,None)

    def test_unstable(self):
        self.replay(('进入关卡',(.5,.5)),('未识别',None))
        self.session.gesture.assert_not_called()

    def test_observe(self):
        self.session.observe=True
        self.replay(*[('进入关卡',(.5,.5))]*3)
        self.session.gesture.assert_not_called()

    def test_observe_reports_actual_stage_and_never_clicks(self):
        report=Mock()
        self.session.observe=True
        self.stop.is_set.side_effect=[False]*10+[True,True]
        team=('当前阵容出战',(.78,.94))
        with patch.object(tasks,'mainline',side_effect=[team,team,('战斗中',None),team,team]), \
             patch.object(tasks,'_battle_stage',side_effect=[(40,70),(40,71)]):
            tasks.run(self.session,self.stop,self.emit,'main',1,on_stage=report)
        self.assertEqual([item.args[0] for item in report.call_args_list],[(40,70),(40,71)])
        self.session.gesture.assert_not_called()

    def test_slow_detection_cannot_press_old_position(self):
        with patch.object(tasks.time,'perf_counter',side_effect=[0,1,2.5]):
            self.replay(*[('进入关卡',(.5,.5))]*2)
        self.session.gesture.assert_not_called()

    def test_no_success_report_if_cancelled_at_send(self):
        self.session.gesture.return_value=False
        self.replay(*[('进入关卡',(.5,.5))]*2)
        self.assertNotIn('已操作',str(self.emit.call_args_list))

    def test_bind_map_does_not_fill_preview_from_old_stage(self):
        with patch.object(tasks,'mainline',return_value=('进入关卡',(.5,.5))), \
             patch.object(tasks,'_battle_stage') as stage:
            self.assertIsNone(tasks.formation_stage(self.session.raw_capture(),self.session.box()))
        stage.assert_not_called()

    def test_unknown(self):
        im=np.zeros((570,326,3),np.uint8)
        self.assertIsNone(tasks.mainline(im)[1])
        self.assertIsNone(tasks.Gold().read(im)[1])

    def test_pending(self):
        gold=tasks.Gold()
        data=dict(state='gold_single',pending=True,buttons=[(305,900)])
        with patch.object(gold.v,'detect',return_value=(None,data)),patch.object(gold.v,'has',return_value=True):
            self.assertEqual(gold.read(None)[0],'返回地图')

    def test_full(self):
        for name,ok in [('wx-full',True),('partial-count',False)]:
            im=np.zeros((960,432),np.uint8)
            for f,x,y in [('formation',40,637),('auto',290,894),(name,115,638)]:
                a=tasks.template(f,1)
                im[y:y+a.shape[0],x:x+a.shape[1]]=a
            action=tasks.mainline(tasks.cv2.cvtColor(im,tasks.cv2.COLOR_GRAY2BGR))[1]
            self.assertEqual(bool(action),ok)


    @unittest.skipUnless(Path(__file__).with_name('gold_top_current.png').is_file() and Path(__file__).with_name('gold_top_map.png').is_file(),'需要本机游戏截图')
    def test_gold_top_row(self):
        from pathlib import Path
        def load(name):
            return tasks.cv2.imdecode(np.frombuffer(Path(__file__).with_name('gold_top_'+name+'.png').read_bytes(),np.uint8),1)
        gold=tasks.Gold()
        frame=load('map')
        for width in (330,356,379,392,486,540):
            label,point=gold.read(tasks.cv2.resize(frame,(width,round(width*663/379))))
            self.assertEqual(label,'查看总攻')
            self.assertAlmostEqual(point[0]*379,233,delta=3)
            self.assertAlmostEqual(point[1]*663,97,delta=3)
        self.assertEqual(gold.read(load('current')),('地图等待新总攻',None))
        with patch.object(tasks.time,'monotonic',return_value=10) as clock:
            gold.sent('查看总攻')
            self.assertIsNone(gold.read(frame)[1])
            clock.return_value=14
            self.assertEqual(gold.read(frame)[0],'查看总攻')
            gold.sent('查看总攻')
            detail=dict(state='gold_single',buttons=[(300,905)],pending=False)
            with patch.object(gold.v,'detect',return_value=(None,detail)):
                self.assertEqual(gold.read(None)[0],'申请参与')
            clock.return_value=20
            self.assertIsNone(gold.read(frame)[1])

    def test_gold_stable_near_rounding_boundary(self):
        self.stop.is_set.side_effect=[False]*4+[True,True]
        with patch.object(tasks.Gold,'read',side_effect=[
                ('查看总攻',(.615,.1455)),('查看总攻',(.614,.1449))]),patch.object(tasks.Gold,'sent'):
            tasks.run(self.session,self.stop,self.emit,'gold',1)
        self.session.gesture.assert_called_once()
        self.emit.assert_any_call('已操作「查看总攻」，等待确认')

    @unittest.skipUnless(Path(__file__).with_name('main_boss_428.png').is_file() and Path(__file__).with_name('main_boss_team_428.png').is_file(),'需要本机游戏截图')
    def test_boss_map_and_formation(self):
        from pathlib import Path
        cv=tasks.cv2
        def load(name):
            data=Path(__file__).with_name(name).read_bytes()
            return cv.imdecode(np.frombuffer(data,np.uint8),1)
        world=load('main_boss_428.png')
        team=load('main_boss_team_428.png')
        for width in (285,326,330,356,379,392,400,428,486,534,712,900):
            for frame,label,x,y in [(world,'进入关卡',.5,.88),(team,'当前阵容出战',.78,.94)]:
                action,point=tasks.mainline(cv.resize(frame,(width,round(width*748/428))))
                self.assertEqual(action,label)
                self.assertAlmostEqual(point[0],x,delta=.03)
                self.assertAlmostEqual(point[1],y,delta=.02)
        for frame in (world,team):
            self.assertIsNone(tasks.mainline(frame//2)[1])
            frame[:625]=0
            self.assertIsNone(tasks.mainline(frame)[1])

    @unittest.skipUnless(Path(__file__).with_name('main_reward.png').is_file(),'需要本机游戏截图')
    def test_milestone_controls(self):
        from pathlib import Path
        cv=tasks.cv2
        raw=cv.imdecode(np.frombuffer(Path(__file__).with_name('main_reward.png').read_bytes(),np.uint8),1)
        for w in (285,356,428,534,712):
            im=cv.resize(raw,(w,round(w*748/428)))
            label,pt=tasks.mainline(im)
            self.assertEqual(label,'领取通关奖励')
            self.assertAlmostEqual(pt[0],.375,delta=.02)
            self.assertIsNone(tasks.mainline(im//3)[1])
        raw[345:460,88:232]=0
        self.assertEqual(tasks.mainline(raw)[0],'奖励页返回')
        raw[310:391,:80]=0
        self.assertIsNone(tasks.mainline(raw)[1])

    def test_milestone_sequence(self):
        claim=('领取通关奖励',(.37,.56))
        close=('奖励页返回',(.5,.96))
        enter=('进入关卡',(.49,.88))
        self.replay(claim,claim,claim,claim,('未识别',None),close,close,enter,enter)
        self.assertEqual(self.session.gesture.call_count,3)
        self.assertEqual(self.session.gesture.call_args_list[1].args,(163,591,None))

    def test_milestone_observe(self):
        self.session.observe=True
        self.replay(*[('领取通关奖励',(.37,.56))]*3)
        self.session.gesture.assert_not_called()

    def battle_clicks(self,stages,labels,seconds):
        clock=[0]
        def capture():
            clock[0]=next(seconds)
            return Image.new('RGB',(326,614))
        self.session.raw_capture.side_effect=capture
        self.stop.is_set.side_effect=[False]*2*len(labels)+[True,True]
        auto=Mock()
        auto.prepare.return_value=False
        with patch.object(tasks,'mainline',side_effect=labels), \
             patch.object(tasks,'_battle_stage',side_effect=stages), \
             patch.object(tasks.time,'monotonic',side_effect=lambda:clock[0]):
            tasks._loop(self.session,self.stop,self.emit,'main',100,auto)
        auto.prepare.assert_called_once()
        auto.apply.assert_not_called()

    def test_one_verified_battle_retry(self):
        label=('当前阵容出战',(.78,.94))
        other=('当前阵容出战',(.79,.94))
        self.battle_clicks([(40,5)]*2,[label,label,other,other,other,('战斗中',None)],iter([0,1,2,3,4.1,5]))
        self.assertEqual(self.session.gesture.call_count,2)
        self.assertEqual(self.session.gesture.call_args.args[0],round(.79*326))

    def test_battle_retry_limit(self):
        with self.assertRaisesRegex(RuntimeError,'已补点一次'):
            self.battle_clicks([(40,5)]*2,[('当前阵容出战',(.78,.94))]*6,iter([0,1,3,5,8,14]))
        self.assertEqual(self.session.gesture.call_count,2)

    def test_battle_retry_requires_same_stage_and_button(self):
        label=('当前阵容出战',(.78,.94))
        for stages,last in [([(40,5),(40,6)],label),([None],label),([(40,5)],('当前阵容出战',(.68,.94)))]:
            self.session.gesture.reset_mock()
            self.battle_clicks(stages,[label,label,last,last],iter([0,1,3,5]))
            self.session.gesture.assert_called_once()

    def test_battle_transition_never_retries(self):
        self.battle_clicks([(40,5)],[('当前阵容出战',(.78,.94))]*2+[('未识别',None),('战斗中',None)],iter([0,1,4,6]))
        self.session.gesture.assert_called_once()
