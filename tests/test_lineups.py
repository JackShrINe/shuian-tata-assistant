import unittest
from unittest.mock import Mock,patch
import numpy as np
from PIL import Image
import wechat_lineups as lineups
import wechat_tasks as tasks

class Lineups(unittest.TestCase):
    def test_current(self):
        items=lineups.guides((37,10))
        self.assertEqual(len({g.key for g in items}),6)
        self.assertTrue(all(len(g.units)==15 and len(g.board)==25 for g in items))
        self.assertFalse(lineups.guides((999,999)))

    def test_preference(self):
        items=lineups.guides((37,10))
        self.assertIsNone(lineups.choose((37,10),set(),set()))
        found=set(lineups.family_by_sprite().values())
        self.assertEqual(lineups.choose((37,10),{items[0].key},found)[0],2)
        self.assertIsNone(lineups.choose((37,10),{g.key for g in items},found))

    def test_unconfirmed_stage(self):
        detector=Mock()
        detector.read_stage.return_value=Mock(template=(37,10),ocr=(37,1))
        with self.assertRaises(RuntimeError):lineups.badge(np.zeros((570,326,3),np.uint8),detector)

    def test_missing_before_clear(self):
        a=lineups.Auto.__new__(lineups.Auto)
        a.tried={};a.emit=Mock();a.portraits=Mock();a.sprites={}
        a.read=lambda:setattr(a,'stage',(37,10))
        a.move=Mock()
        with patch.object(lineups,'identify356',return_value=list(lineups.guides((37,10))[0].key)), \
             patch.object(lineups,'rack_pages',return_value=[False]),patch.object(lineups,'cards356',return_value={}):
            a.read=lambda:(setattr(a,'stage',(37,10)),None)
            with self.assertRaisesRegex(RuntimeError,'保留原阵'):a.apply()
        a.move.assert_not_called()

    def test_after_failure(self):
        stop=Mock()
        stop.is_set.side_effect=[False]*12+[True,True]
        session=Mock(observe=False)
        session.raw_capture.return_value=Image.new('RGB',(326,614))
        session.box.return_value=(0,44,326,614)
        auto=Mock(stage=(37,10))
        auto.apply.return_value=(37,10)
        retry=('战败后重试',(.3,.9))
        start=('当前阵容出战',(.8,.9))
        with patch.object(tasks,'mainline',side_effect=[retry]*2+[start]*4):
            tasks._loop(session,stop,Mock(),'main',float('inf'),auto)
        auto.apply.assert_called_once()
        auto.read.assert_called_once()
        self.assertEqual(session.gesture.call_count,2)

    def test_failed_drag_no_battle(self):
        session=Mock(observe=False)
        session.raw_capture.return_value=Image.new('RGB',(326,614))
        session.box.return_value=(0,44,326,614)
        stop=Mock();stop.is_set.return_value=False
        auto=Mock(cleared=True)
        auto.apply.side_effect=RuntimeError('落点未确认')
        with patch.object(lineups,'Auto',return_value=auto),patch.object(tasks,'mainline',side_effect=[
            ('战败后重试',(.3,.9))]*2+[('当前阵容出战',(.8,.9))]*2):
            with self.assertRaisesRegex(RuntimeError,'换阵尚未完成'):
                tasks.run(session,stop,Mock(),'main',2,True)
        session.gesture.assert_called_once()
        auto.ocr.close.assert_called_once()

    def test_in_place_swaps(self):
        guides=lineups.guides((37,10))
        for a in guides:
            for b in guides:
                board=list(a.key)
                swaps, replacements=lineups.plan356(board,b.key)
                for src,dst in swaps:
                    self.assertTrue(board[src])
                    board[src],board[dst]=board[dst],board[src]
                for family,dst in replacements.items():
                    self.assertTrue(board[dst])
                    self.assertNotIn(family,board)
                    board[dst]=family
                self.assertEqual(tuple(board),b.key)

    @patch.object(lineups,'supplemental',lambda: {})  # Original snapshot fixture
    def test_mixed_boards(self):
        before=lineups.guides((37,10))[0].key
        after=lineups.guides((37,11))[0].key
        swaps,missing=lineups.plan356(before,after)
        self.assertEqual(len(swaps),12)
        self.assertEqual(missing,{'frugling':10,'taptail':16})
        with self.assertRaises(ValueError):
            lineups.plan356(before,lineups.guides((37,11))[2].key)

    def test_pages_reverse_from_current(self):
        for start in range(7):
            for direction in (True,False):
                page=start
                def slide(auto,left):
                    nonlocal page
                    n=page+(-1 if left else 1)
                    if not 0<=n<7:return True
                    page=n
                    return False
                with patch.object(lineups,'slide356',slide):
                    visited=[page for _ in lineups.rack_pages(None,direction)]
                    self.assertEqual(start,visited[0])
                    self.assertEqual(set(range(7)),set(visited))

    def test_slide_requires_both_rows_stable(self):
        still=np.zeros((622,356,3),np.uint8)
        moved=still.copy()
        moved[468:494]=255
        auto=Mock()
        auto.read.return_value=(still,None)
        with patch.object(lineups,'native',side_effect=[still,still,moved,moved,moved]) as cap:
            self.assertFalse(lineups.slide356(auto,False))
            self.assertEqual(cap.call_count,5)
        with patch.object(lineups,'native',side_effect=[still,moved]*17):
            with self.assertRaisesRegex(RuntimeError,'未停稳'):lineups.slide356(auto,False)

    def test_move_waits_without_double_drag(self):
        before=np.zeros((622,356,3),np.uint8)
        after=before.copy()
        for j in (6,8):
            x,y=lineups.slot356(j)
            after[y-14:y+14,x-14:x+14]=200
        auto=Mock()
        auto.read.side_effect=[(before,None),(before,None),(after,None)]
        lineups.move_checked(auto,6,8)
        auto.move.assert_called_once()
        auto.read.side_effect=[(before,None)]*4
        with self.assertRaisesRegex(RuntimeError,'未确认'):lineups.move_checked(auto,6,8)
        self.assertEqual(auto.move.call_count,2)

    @patch.object(lineups,'supplemental',lambda: {})  # Original snapshot fixture
    def test_reverse_replacement_flow(self):
        auto=Mock(stage=(37,11),tried={})
        auto.read.return_value=(None,None)
        page=0
        def slide(auto,left):
            nonlocal page
            page+=-1 if left else 1
            self.assertTrue(0<=page<=6)
            return False
        def cards(auto,im,wanted):
            return {f:(70,416) for f,i in [('frugling',1),('taptail',6)] if page==i and f in wanted}
        source=lineups.guides((37,10))[0].key
        with patch.object(lineups,'identify356',side_effect=lambda _:list(source)), \
             patch.object(lineups,'slide356',side_effect=slide) as swipe, \
             patch.object(lineups,'cards356',cards),patch.object(lineups,'card_selected',return_value=False), \
             patch.object(lineups,'move_checked') as move,patch.object(lineups,'replace356') as place, \
             patch.object(lineups,'record356') as save:
            lineups.run356(auto)
            self.assertEqual(move.call_count,12)
            self.assertEqual(swipe.call_count,11)
            self.assertEqual([c.args[2] for c in place.call_args_list],['taptail','frugling'])
            self.assertEqual(tuple(save.call_args.args[1]),lineups.guides((37,11))[0].key)

    def test_scale_and_offset_on_drag(self):
        a=lineups.Auto.__new__(lineups.Auto)
        a.check=Mock()
        a.stop=Mock()
        a.session=Mock()
        for w,h in [(326,570),(356,622),(534,933),(712,1244),(427,746)]:
            a.session.box.return_value=(7,47,7+w,47+h)
            a.move((90,416),(248,416))
            a.session.gesture.assert_called_with(7+round(90*w/356),47+round(416*h/622),
                                                 (7+round(248*w/356),47+round(416*h/622)))
            self.assertEqual(lineups.canonical(np.zeros((h,w,3),np.uint8)).shape,(622,356,3))
        with self.assertRaisesRegex(RuntimeError,'比例异常'):
            lineups.canonical(np.zeros((666,356,3),np.uint8))

    def test_resampled_board_rejects_swapped_units(self):
        ref=np.full((182,186,3),140,np.uint8)
        for i,color in [(0,(15,25,230)),(1,(230,25,15))]:
            x=21+36*i
            ref[6:32,x-13:x+13]=color
            ref[6:32:2,x-13:x+13]=255
        sample=lineups.cv2.GaussianBlur(ref,(3,3),.50)
        refs=np.stack([ref]*3)
        self.assertTrue(lineups.board_matches(refs,np.stack([sample]*5)))
        swapped=sample.copy()
        swapped[:,6:36],swapped[:,42:72]=sample[:,42:72],sample[:,6:36]
        self.assertFalse(lineups.board_matches(refs,np.stack([swapped]*5)))


    def test_stage_native_and_scaled(self):
        from pathlib import Path
        cv=lineups.cv2
        raw=np.zeros((748,428,3),np.uint8)
        raw[:46,140:240]=cv.imdecode(np.frombuffer(Path(__file__).with_name('stage_428.png').read_bytes(),np.uint8),1)
        ocr=Mock()
        ocr.read.return_value=['37-25']*3
        detector=lineups.Detector(ocr)
        for width in (285,326,330,356,379,392,400,428,486,534,712,900):
            with self.subTest(width=width):
                frame=cv.resize(raw,(width,round(width*622/356)),interpolation=cv.INTER_CUBIC)
                stage,g=lineups.badge(frame,detector,lineups.canonical(frame))
                self.assertEqual(stage,(37,25))
                self.assertEqual(g.shape,(755,432))

    def test_stage_conflicting_retries(self):
        detector=Mock()
        detector.read_stage.side_effect=[Mock(template=None,ocr=(37,25)),Mock(template=(37,26),ocr=(37,26))]
        with self.assertRaisesRegex(RuntimeError,'不一致'):
            lineups.badge(np.zeros((622,356,3),np.uint8),detector)

    @patch.object(lineups,'supplemental',lambda: {})  # Original snapshot fixture
    def test_37_55_fill_and_apply(self):
        board=[None]*6+['manteeny','snowcub','zappur','pyropup','taptail',
            'ashlarva','funglet','cheerling',None,'punchimp','buddi','droppit',
            'dewgrub','blueflick','clucky',None,'frostnip',None,None]
        stage=(37,55)
        guide=lineups.guides(stage)[0]
        _,goal,fill=lineups.candidate_boards(stage,board,{tuple(board)})[0]
        self.assertEqual(fill,('punchimp',20))
        self.assertEqual(len(set(goal)-{None}),15)
        self.assertTrue(all(not f or goal[i]==f for i,f in enumerate(guide.key)))
        auto=Mock(stage=stage,tried={})
        auto.read.return_value=(None,None)
        with patch.object(lineups,'identify356',side_effect=lambda _:list(board)),              patch.object(lineups,'rack_pages',side_effect=lambda *args:[False]),              patch.object(lineups,'cards356',side_effect=lambda a,im,pending:{f:(70,416) for f in pending}),              patch.object(lineups,'card_selected',return_value=False),              patch.object(lineups,'move_checked') as move,patch.object(lineups,'replace356') as replace,              patch.object(lineups,'record356') as record:
            self.assertEqual(lineups.run356(auto),stage)
            self.assertEqual(move.call_count,7)
            self.assertEqual(replace.call_count,3)
            self.assertEqual(tuple(record.call_args.args[1]),goal)
            self.assertIn(goal,auto.tried[stage])
        with self.assertRaisesRegex(RuntimeError,'均已试过'):
            lineups.candidate_boards(stage,list(goal),{goal})
        with self.assertRaisesRegex(RuntimeError,'暂无攻略'):
            lineups.candidate_boards((999,999),board,set())

    @patch.object(lineups,'supplemental',lambda: {})  # Original snapshot fixture
    def test_prefer_full_and_keep_extra(self):
        board=list(lineups.guides((37,10))[0].key)
        short=lineups.guides((37,55))[0]
        full=lineups.guides((37,11))[0]
        with patch.object(lineups,'guides',return_value=[short,full]):
            candidates=lineups.candidate_boards((37,11),board,{tuple(board)})
            self.assertEqual(candidates[0],(2,full.key,None))
            self.assertEqual(candidates[1][0],1)
        current=list(short.key)
        current[23]='punchimp'
        self.assertEqual(lineups.complete_board(current,short.key)[0],tuple(current))


    def test_source_priority(self):
        stage=(39,1)
        entries=lineups.guides(stage)
        self.assertEqual(lineups.source_name(entries[0].url),'塔塔鱼（国服）')
        self.assertEqual(lineups.source_name(entries[1].url),'Critter Formations')
        board=list(lineups.guides((37,63))[0].key)
        seen={tuple(board)}
        self.assertEqual(lineups.candidate_boards(stage,board,seen)[0][1],entries[0].key)
        seen.add(entries[0].key)
        self.assertEqual(lineups.candidate_boards(stage,board,seen)[0][1],entries[1].key)
        for stage in [(37,55),(37,63)]:
            full,short=lineups.guides(stage)
            self.assertEqual(lineups.source_name(full.url),'Critter Formations')
            self.assertEqual((len(full.units),len(short.units)),(15,14))
            self.assertEqual(len(set(full.key)-{None}),15)

    def test_recover_unrecorded_board_from_slots(self):
        rng=np.random.default_rng(37)
        board=[None]*10+[str(i) for i in range(15)]
        frames=np.full((9,182,186,3),170,np.uint8)
        for i in range(10,25):
            tile=rng.integers(0,256,(13,13,3),dtype=np.uint8)
            lineups.slot_images(frames,i)[:]=tile.repeat(2,axis=0).repeat(2,axis=1)
        samples={}
        lineups.add_slot_samples(samples,board,frames)
        library={k:np.concatenate(v) for k,v in samples.items()}
        new=frames.copy()
        for i in range(25):
            lineups.slot_images(new,i)[:]=lineups.slot_images(frames,24-i)
        def read():
            return lineups.recognize_slots(new,library,lambda:None)
        self.assertEqual(read(),board[::-1])
        library['lookalike']=library['14'].copy()
        with self.assertRaisesRegex(RuntimeError,'第 1 行第 1 列'):read()
        del library['lookalike']
        lineups.slot_images(new,0)[:]=0
        with self.assertRaisesRegex(RuntimeError,'未认清'):read()
        lineups.slot_images(new,0)[:]=lineups.slot_images(new,1)
        with self.assertRaisesRegex(RuntimeError,'15 名不同角色'):read()

    def test_slot_alignment_keeps_identity_and_rejects_lookalikes(self):
        rng=np.random.default_rng(3868)
        board=[None]*5+[str(i) for i in range(15)]+[None]*5
        frames=np.full((10,182,186,3),170,np.uint8)
        library={None:np.full((1,26,26,3),170,np.uint8)}
        for i,f in enumerate(board):
            if f is None:continue
            tile=rng.integers(0,256,(5,5,3),dtype=np.uint8).repeat(6,0).repeat(6,1)[:26,:26]
            library[f]=tile[None]
            dx,dy={7:(2,0),10:(3,1),15:(-2,-2)}.get(i,(0,0))
            lineups.slot_images(frames,i,dx,dy)[:]=tile
        def read():return lineups.recognize_slots(frames,library,lambda:None)
        self.assertEqual(read(),board)
        # A rival with an equally good match at a different offset must block.
        # Match only after alignment, with neither candidate strong at centre.
        library['similar']=lineups.slot_images(frames,7,3,0)[:1].copy()
        with self.assertRaisesRegex(RuntimeError,'第 2 行第 3 列'):read()
        del library['similar']
        lineups.slot_images(frames,7)[:]=0
        with self.assertRaisesRegex(RuntimeError,'第 2 行第 3 列'):read()

    def test_chapter_change_is_not_a_formation_change(self):
        rng=np.random.default_rng(3905)
        board=[None]*5+[str(i) for i in range(15)]+[None]*5
        old=np.full((10,182,186,3),(99,128,212),np.uint8)
        for i,f in enumerate(board):
            if f is not None:
                tile=rng.integers(0,256,(13,13,3),dtype=np.uint8)
                lineups.slot_images(old,i)[:]=tile.repeat(2,0).repeat(2,1)
        new=old.copy()
        for i,f in enumerate(board):
            if f is None:lineups.slot_images(new,i)[:]=(121,205,235)
        samples={}
        lineups.add_slot_samples(samples,board,old)
        library={k:np.concatenate(v) for k,v in samples.items()}
        self.assertFalse(lineups.board_matches(old,new))
        self.assertTrue(lineups.board_matches(old,new,board))
        self.assertFalse(lineups.board_matches(old,new,[None]*25))
        def read():return lineups.recognize_slots(new,library,lambda:None)
        self.assertEqual(read(),board)
        # A moved unit must invalidate the old board even on the new terrain.
        lineups.slot_images(new,0)[:]=lineups.slot_images(new,5)
        lineups.slot_images(new,5)[:]=(121,205,235)
        self.assertFalse(lineups.board_matches(old,new,board))
        moved=board.copy()
        moved[0],moved[5]=moved[5],None
        self.assertEqual(read(),moved)
        # A 15th character without a reference cannot be treated as empty.
        lineups.slot_images(new,0)[:]=0
        with self.assertRaisesRegex(RuntimeError,'保留原阵'):read()

    def test_shape_check_for_borderline_aligned_slot(self):
        rng=np.random.default_rng(3906)
        board=[None]*5+[str(i) for i in range(15)]+[None]*5
        frames=np.full((10,182,186,3),160,np.uint8)
        library={None:np.full((1,26,26,3),160,np.uint8)}
        for i,f in enumerate(board):
            if f is None:continue
            tile=rng.integers(20,230,(5,5,3),dtype=np.uint8).repeat(6,0).repeat(6,1)[:26,:26]
            library[f]=tile[None]
            lineups.slot_images(frames,i)[:]=tile
        lineups.slot_images(frames,8,2,0)[:]=library[board[8]]+18
        self.assertEqual(lineups.recognize_slots(frames,library,lambda:None),board)

    def test_dark_chapter_preserves_character_edges(self):
        rng=np.random.default_rng(405)
        board=[None]*5+[str(i) for i in range(15)]+[None]*5
        old=np.full((10,182,186,3),(121,205,235),np.uint8)
        new=np.full_like(old,(60,75,93))
        for i,f in enumerate(board):
            if f is None:continue
            tile=rng.integers(0,256,(26,26,3),dtype=np.uint8)
            for frames in (old,new):
                slot=lineups.slot_images(frames,i)
                if i==10:slot[:,2:24,5:21]=tile[2:24,5:21]
                else:slot[:]=tile
        self.assertTrue(lineups.board_matches(old,new,board))
        samples={}
        lineups.add_slot_samples(samples,board,old)
        library={k:np.concatenate(v) for k,v in samples.items()}
        self.assertEqual(lineups.recognize_slots(new,library,lambda:None),board)
        lineups.slot_images(new,10)[:]=rng.integers(0,256,(26,26,3),dtype=np.uint8)
        self.assertFalse(lineups.board_matches(old,new,board))
        with self.assertRaisesRegex(RuntimeError,'第 3 行第 1 列'):
            lineups.recognize_slots(new,library,lambda:None)
        self.assertFalse(lineups.sprite_match(old[:,:26,:26],new[:,:26,:26]))

    def test_portrait_fallback_for_new_forms(self):
        frames=np.full((22,182,186,3),128,np.uint8)
        for i,sprite,family in [(17,'phosflare','glowfly'),(22,'morphanessa','dewgrub')]:
            face=lineups._sprite_faces(sprite,True)[4]
            lineups.slot_images(frames,i)[:]=face
            self.assertEqual(lineups.recognize_sprite(frames,i,lambda:None),family)
        self.assertIsNone(lineups.recognize_sprite(frames,0,lambda:None))

    def test_portrait_rejects_disagreement_and_weak_votes(self):
        frames=np.full((22,182,186,3),128,np.uint8)
        strong=np.full(8,.65)
        weak=np.full(8,.2)
        first=[(.65,'a',strong),(.2,'b',weak)]
        for other in [[(.65,'b',strong),(.2,'a',weak)],
                      [(.65,'a',strong),(.60,'b',strong)],
                      [(.65,'a',strong),(.2,'b',np.array([.64]*4+[.1]*4))]]:
            with patch.object(lineups,'_rank_sprites',side_effect=[first,other]):
                self.assertIsNone(lineups.recognize_sprite(frames,17,lambda:None))
        with self.assertRaisesRegex(RuntimeError,'中止'):
            lineups.recognize_sprite(frames,17,Mock(side_effect=RuntimeError('中止')))

    def test_cached_layout_needs_fresh_confirmation(self):
        board=list(lineups.guides((37,10))[0].key)
        auto=Mock(stage=(37,10),verified_layout=((37,10),tuple(board),np.zeros((22,182,186,3),np.uint8)))
        with patch.object(lineups,'native',return_value=np.zeros((622,356,3),np.uint8)), \
             patch.object(lineups,'board_matches',return_value=True) as compare:
            answer=lineups.identify356(auto)
            self.assertEqual(answer,board)
            answer.reverse()
            self.assertEqual(auto.verified_layout[1],tuple(board))
            self.assertEqual(compare.call_count,1)
            self.assertEqual(len(compare.call_args.args[1]),22)
            auto.read.assert_called_once()
