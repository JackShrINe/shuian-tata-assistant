# SPDX-License-Identifier: GPL-3.0-only
"""Offline regression tests using synthetic boards, never the live game."""
import random
import unittest
from itertools import combinations
from pathlib import Path
from threading import Event
from unittest.mock import patch

import cv2
import numpy as np
from treasure.inventory import load_gray, detect_inventory, inventory_templates, json_load_catalog
from treasure.pipeline import (analyse, calculate, recommend, summary, fingerprint,
                               Stability, ActionGate, RecognitionIssue)
from treasure.solver import solve, SolveLimit
from treasure.vision import detect, fragment_templates, match_fragment, normalised_pixels

ROOT = Path(__file__).resolve().parents[1] / "treasure"


class SolverTests(unittest.TestCase):
    def test_reference_screenshot(self):
        r=solve(5,[dict(w=1,h=3,count=3)])
        self.assertEqual(r.total,1638)
        expected=[[24,33,43,33,24],[33,38,43,38,33],[43,43,44,43,43],[33,38,43,38,33],[24,33,43,33,24]]
        self.assertEqual([round(p*100) for p in r.probabilities],sum(expected,[]))
        self.assertEqual(r.best,[12])

    def test_against_independent_brute_force_with_hits_and_misses(self):
        rng=random.Random(11);n=4
        choices=[]
        for w,h in [(1,2),(2,1)]:
            for y in range(n-h+1):
                for x in range(n-w+1):
                    choices.append(set((y+dy)*n+x+dx for dy in range(h) for dx in range(w)))
        for trial in range(12):
            cells=['?']*(n*n)
            for i in rng.sample(range(16),4):cells[i]=rng.choice('.H')
            allowed=[]
            for a,b in combinations(choices,2):
                if a&b:continue
                u=a|b
                if any((c=='.' and i in u) or (c=='H' and i not in u) for i,c in enumerate(cells)):continue
                allowed.append(u)
            r=solve(n,[dict(w=1,h=2,count=2)],cells)
            self.assertEqual(r.total,len(allowed))
            if allowed:
                for i,p in enumerate(r.probabilities):self.assertAlmostEqual(p,sum(i in u for u in allowed)/len(allowed))

    def test_conflict_and_completion(self):
        self.assertEqual(solve(3,[dict(w=2,h=2,count=1)],'.'*9).total,0)
        r=solve(3,[],'.'*9);self.assertEqual(r.total,1);self.assertEqual(r.best,[])

    def test_limits_never_return_fake_exact_probabilities(self):
        with self.assertRaises(SolveLimit):solve(7,[dict(w=1,h=3,count=5)],state_limit=1)

    def test_stop_and_malformed_cells(self):
        stop=Event()
        stop.set()
        with self.assertRaises(SolveLimit):
            solve(7,[dict(w=1,h=3,count=5)],stop=stop)
        with self.assertRaises(ValueError):
            solve(7,[],[])

    def test_five_and_seven_cell_layouts(self):
        r=solve(5,[dict(w=1,h=2,count=4),dict(w=1,h=3,count=1)])
        self.assertEqual(r.total,418932)
        self.assertEqual(r.best,[12])
        r=solve(7,[dict(w=1,h=2,count=2),dict(w=2,h=2,count=2),dict(w=2,h=4,count=1)])
        self.assertEqual(r.total,9804976)


def synthetic_frame(n=5, item='console'):
    frame=np.full((900,500,3),(88,43,30),np.uint8)
    frame[166:322,160:336]=(94,98,102)
    mask=load_gray(f'inventory-ref-{item}.png')
    scale=min(72/mask.shape[1],85/mask.shape[0])
    mask=cv2.resize(mask,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA)
    h,w=mask.shape
    y,x=166+(156-h)//2,160+(176-w)//2
    frame[y:y+h,x:x+w][mask>100]=(65,46,60)
    for i in range(n*n):
        x,y=24+64*(i%n),420+64*(i//n)
        frame[y:y+61,x:x+61]=(240,188,80)
    return frame


def tile(frame,n,index):
    x,y=33+64*(index%n),429+64*(index//n)
    return frame[y:y+48,x:x+48]


def fragment(filename):
    data=(ROOT/'templates'/filename).read_bytes()
    return cv2.imdecode(np.frombuffer(data,np.uint8),cv2.IMREAD_COLOR)


class TemplateTests(unittest.TestCase):
    def test_catalogue_silhouettes_and_seven_dimensions(self):
        items=json_load_catalog()['items']
        self.assertEqual(len(items),11)
        self.assertEqual({(p['w'],p['h']) for p in items},
                         {(1,2),(1,3),(1,4),(2,2),(2,3),(2,4),(3,3)})
        for item in items:
            with self.subTest(item=item['id']):
                inv=detect_inventory(synthetic_frame(item=item['id']))
                self.assertFalse(inv.unknown)
                self.assertEqual(inv.remaining,[dict(w=item['w'],h=item['h'],count=1)])
        self.assertEqual(summary(detect_inventory(synthetic_frame(item='trumpet'))),'喇叭（1x3）x1')

    def test_all_masks_and_rotations_are_local_and_match(self):
        templates=fragment_templates()
        self.assertEqual(len(templates),100)
        frame=synthetic_frame(7)
        expected={name for name,_,_ in inventory_templates()}
        expected.update(f'stage-{stage}.png' for stage in [3,4,5,6,9])
        for _,rule in templates:
            name=rule['file']
            expected.add(name)
            with self.subTest(name=name):
                tile(frame,7,24)[:]=fragment(name)
                score,matched=match_fragment(frame,7,(25,421,448,448),3,3)
                self.assertEqual(matched['file'],name)
                self.assertGreater(score,.92)
        self.assertEqual(expected,{p.name for p in (ROOT/'templates').glob('*.png')})

    def test_batched_correlation_matches_opencv(self):
        rng=np.random.default_rng(41)
        images=rng.integers(0,256,(4,48,48,3),dtype=np.uint8)
        values=normalised_pixels(images)@normalised_pixels(images).T
        for i in range(4):
            for j in range(4):
                expected=float(cv2.matchTemplate(images[i],images[j],cv2.TM_CCOEFF_NORMED)[0,0])
                self.assertAlmostEqual(float(values[i,j]),expected,places=5)

    def test_ninth_stage_and_small_syringe(self):
        frame=np.full((570,350,3),(88,43,30),np.uint8)
        frame[166:247,160:252]=(94,98,102)
        # Low resolution leaves the syringe and cola with similar aspect ratios.
        mask=cv2.resize(load_gray('inventory-ref-syringe.png'),(8,19),interpolation=cv2.INTER_AREA)
        for x in (184,216):
            frame[184:203,x:x+8][mask>100]=(65,46,60)
        mask=load_gray('stage-9.png')
        h,w=mask.shape
        frame[40:40+h,95:95+w][mask>100]=255
        inv=detect_inventory(frame)
        self.assertEqual(inv.stage,9)
        self.assertEqual(inv.remaining,[dict(w=1,h=2,count=2)])
        frame[40:40+h,95:95+w]=(88,43,30)
        self.assertIsNone(detect_inventory(frame).stage)


class PipelineTests(unittest.TestCase):
    def test_center_fragment_and_sidebar_mapping(self):
        im=synthetic_frame()
        tile(im,5,12)[:]=fragment('fragment-console-fragment-0.png')
        direct=analyse(im)
        self.assertEqual((direct.cells[11],direct.cells[12]),('K','D'))
        self.assertEqual(recommend(direct,calculate(direct))[:2],(11,1.0))
        sidebar=np.full((900,377,3),255,np.uint8)
        wide=analyse(np.concatenate([sidebar,im],axis=1))
        self.assertNotEqual(wide.key,direct.key)
        self.assertEqual(wide.evidence_key,direct.evidence_key)
        x,y=direct.board.center(11)
        self.assertEqual(wide.board.center(11),(x+377,y))

    def test_known_shapes_and_directions(self):
        cases=[
            ('console','console-screen-fragment',[25]),
            ('radio','radio-controls-large',[17,18,25,31,32]),
            ('radio','radio-grille',[16,17,18,23,25]),
            ('trumpet','trumpet-bell',[22,23]),
            ('trumpet','trumpet-mouthpiece',[10,17]),
            ('trumpet','trumpet-middle',[17,31]),
            ('cyberlimb','cyberlimb-top',[31,38,45]),
            ('zine','zine-lower-left',[17,18,25]),
            ('magazine','magazine-lower-right',[16,17,23]),
            ('syringe','syringe-tip-32',[31]),
            ('statue','statue-body-18',[22,23,25,29,30,31,32]),
            ('cola','cola-cap-9',[31,38]),
            ('cola','cola-middle',[17,31]),
        ]
        for item,name,certain in cases:
            with self.subTest(name=name):
                im=synthetic_frame(7,item)
                tile(im,7,24)[:]=fragment(f'fragment-{name}-0.png')
                scene=analyse(im)
                if name=='radio-controls-large':
                    self.assertGreater(scene.board.blue_scores[24],.55)
                self.assertEqual(scene.cells[24],'D')
                self.assertEqual(scene.certain,certain)
                self.assertEqual(calculate(scene).total,1)

    def test_multiple_exposed_radio_cells_subtract_one_piece(self):
        im=synthetic_frame(6,'radio')
        for i in [16,17,22,23]:
            name=f'radio-body-{i}' if i!=22 else 'radio-controls-large'
            tile(im,6,i)[:]=fragment(f'fragment-{name}-0.png')
        scene=analyse(im)
        self.assertEqual(scene.certain,[28,29])
        self.assertEqual(scene.remaining,[dict(w=2,h=3,count=0)])

    def test_invalid_image_and_missing_inventory_never_guess(self):
        for invalid in (None,np.zeros((5,5),np.uint8),np.zeros((900,500,3),np.uint8)):
            with self.assertRaises(RecognitionIssue) as caught:
                analyse(invalid)
            self.assertEqual(caught.exception.stage,'inventory')

    def test_unknown_inventory_prevents_board_analysis(self):
        im=synthetic_frame()
        im[166:322,160:336]=(94,98,102)
        im[180:280,170:320]=(65,46,60)
        with patch('treasure.pipeline.detect') as board:
            with self.assertRaises(RecognitionIssue) as caught:
                analyse(im)
            board.assert_not_called()
        self.assertTrue(caught.exception.inventory.unknown)

    def test_unsupported_fragment_preserves_inventory(self):
        im=synthetic_frame()
        observed=[]
        tile(im,5,12)[:]=(30,200,220)
        with self.assertRaisesRegex(RecognitionIssue,'请玩家点击或反馈截图') as caught:
            analyse(im,on_inventory=observed.append)
        self.assertIs(caught.exception.inventory,observed[0])
        self.assertEqual(caught.exception.board.cells[12],'!')

    def test_fragment_leading_outside_grid_blocks_recommendation(self):
        im=synthetic_frame()
        tile(im,5,0)[:]=fragment('fragment-console-fragment-0.png')
        self.assertEqual(detect(im).cells[0],'!')
        with self.assertRaises(RecognitionIssue):
            analyse(im)

    def test_inventory_change_alone_does_not_acknowledge_click(self):
        first=analyse(synthetic_frame())
        second=analyse(synthetic_frame(item='cola'))
        self.assertNotEqual(first.key,second.key)
        self.assertEqual(first.evidence_key,second.evidence_key)


class GateTests(unittest.TestCase):
    def test_same_board_is_not_clicked_again(self):
        gate=ActionGate(2)
        self.assertTrue(gate.check('a',0))
        gate.commit('a',0)
        self.assertFalse(gate.check('a',2))
        with self.assertRaises(ValueError):
            gate.check('a',9)

    def test_changed_board_must_wait_and_budget_applies(self):
        gate=ActionGate(1)
        gate.commit('a',0)
        self.assertFalse(gate.check('b',.5))
        with self.assertRaises(ValueError):
            gate.check('b',2)

    def test_three_stable_frames_needed_after_a_change(self):
        im=synthetic_frame()
        scene=analyse(im)
        fp=fingerprint(im,scene)
        st=Stability()
        self.assertFalse(st.observe(scene,fp))
        self.assertFalse(st.observe(scene,fp))
        self.assertTrue(st.observe(scene,fp))
        self.assertFalse(st.observe(scene,255-fp))
        st.clear()
        self.assertFalse(st.observe(scene,fp))


if __name__=='__main__':
    unittest.main()
